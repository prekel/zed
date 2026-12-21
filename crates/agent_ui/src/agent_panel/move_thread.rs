use super::*;
use acp_thread::AgentConnection;
use anyhow::{bail, ensure};
use git::repository::Worktree as GitWorktree;
use gpui::DismissEvent;
use picker::{Picker, PickerDelegate};
use project::agent_server_store::AgentServerCommand;
use std::path::Path;
use ui::{ListItem, ListItemSpacing};
use util::paths::PathStyle;

fn connection(view: &ConversationView, cx: &App) -> Option<Rc<dyn AgentConnection>> {
    view.root_thread(cx)
        .map(|thread| thread.read(cx).connection().clone())
        .or_else(|| view.unloaded_connection(cx))
}

pub(super) fn supports_move(view: &ConversationView, cx: &App) -> bool {
    connection(view, cx).is_some_and(|connection| {
        agent_servers::is_opencode_agent(&connection.telemetry_id())
            || agent_servers::is_codex_agent(connection.agent_id().as_ref())
    })
}

// OpenCode can accept session/load with a stale cwd inside the same Git project
// while silently running tools in the session's new directory.
pub(crate) async fn moved_directory(
    connection: &Rc<dyn AgentConnection>,
    id: &acp_v2::SessionId,
    paths: &PathList,
    cx: &mut AsyncWindowContext,
) -> Option<PathBuf> {
    if !agent_servers::is_opencode_agent(&connection.telemetry_id()) {
        return None;
    }
    let session = Session::new(connection.clone(), id.clone(), paths).ok()?;
    match session.location(false, cx).await {
        Ok(path) => (path != session.source).then_some(path),
        Err(error) => {
            // Older ACP servers may not implement the OpenCode CLI API.
            log::warn!("Could not check OpenCode session location: {error:#}");
            None
        }
    }
}

#[derive(Clone)]
struct Destination {
    path: PathBuf,
    name: SharedString,
    branch: SharedString,
}

impl Destination {
    fn choices(worktrees: &[GitWorktree], source: &Path) -> Vec<Self> {
        let main = worktrees
            .iter()
            .find(|tree| tree.is_main)
            .map(|tree| tree.path.as_path());
        worktrees
            .iter()
            .filter(|tree| !tree.is_bare && tree.path != source)
            .map(|tree| Self {
                path: tree.path.clone(),
                name: tree.directory_name(main, PathStyle::local()).into(),
                branch: tree.display_name().to_owned().into(),
            })
            .collect()
    }
}

pub(super) struct DestinationPicker {
    targets: Vec<Destination>,
    matches: Vec<usize>,
    selected: usize,
    choice: async_channel::Sender<Destination>,
}

impl DestinationPicker {
    fn filter(&mut self, query: &str) {
        let query = query.trim().to_lowercase();
        self.matches = self
            .targets
            .iter()
            .enumerate()
            .filter(|(_, target)| {
                target.name.to_lowercase().contains(&query)
                    || target.branch.to_lowercase().contains(&query)
            })
            .map(|(index, _)| index)
            .collect();
        self.selected = 0;
    }

    fn destination(&self, index: usize) -> Option<&Destination> {
        self.targets.get(*self.matches.get(index)?)
    }
}

impl PickerDelegate for DestinationPicker {
    type ListItem = ListItem;

    fn name() -> &'static str {
        "Move Thread to Worktree"
    }

    fn placeholder_text(&self, _: &mut Window, _: &mut App) -> Arc<str> {
        "Move to worktree…".into()
    }

    fn match_count(&self) -> usize {
        self.matches.len()
    }

    fn selected_index(&self) -> usize {
        self.selected
    }

    fn set_selected_index(&mut self, index: usize, _: &mut Window, _: &mut Context<Picker<Self>>) {
        self.selected = index;
    }

    fn update_matches(
        &mut self,
        query: String,
        _: &mut Window,
        _: &mut Context<Picker<Self>>,
    ) -> Task<()> {
        self.filter(&query);
        Task::ready(())
    }

    fn confirm(&mut self, _: bool, _: &mut Window, cx: &mut Context<Picker<Self>>) {
        if let Some(target) = self.destination(self.selected) {
            self.choice.try_send(target.clone()).log_err();
            cx.emit(DismissEvent);
        }
    }

    fn dismissed(&mut self, _: &mut Window, _: &mut Context<Picker<Self>>) {
        self.choice.close();
    }

    fn render_match(
        &self,
        index: usize,
        selected: bool,
        _: &mut Window,
        _: &mut Context<Picker<Self>>,
    ) -> Option<ListItem> {
        let target = self.destination(index)?;
        Some(
            ListItem::new(index)
                .inset(true)
                .spacing(ListItemSpacing::Sparse)
                .toggle_state(selected)
                .start_slot(
                    Icon::new(if target.branch.is_empty() {
                        IconName::Folder
                    } else {
                        IconName::GitWorktree
                    })
                    .size(IconSize::Small)
                    .color(if selected {
                        Color::Accent
                    } else {
                        Color::Muted
                    }),
                )
                .child(Label::new(target.name.clone()).truncate())
                .when(
                    !target.branch.is_empty() && target.branch != target.name,
                    |item| {
                        item.end_slot(
                            h_flex()
                                .gap_1()
                                .pr_1()
                                .child(
                                    Icon::new(IconName::GitBranch)
                                        .size(IconSize::XSmall)
                                        .color(Color::Muted),
                                )
                                .child(
                                    Label::new(target.branch.clone())
                                        .size(LabelSize::Small)
                                        .color(Color::Muted)
                                        .truncate(),
                                ),
                        )
                    },
                ),
        )
    }

    fn render_footer(&self, _: &mut Window, cx: &mut Context<Picker<Self>>) -> Option<AnyElement> {
        Some(
            h_flex()
                .w_full()
                .border_t_1()
                .border_color(cx.theme().colors().border_variant)
                .px_2p5()
                .py_1p5()
                .child(
                    Label::new("Files and absolute paths stay unchanged")
                        .size(LabelSize::Small)
                        .color(Color::Muted),
                )
                .into_any_element(),
        )
    }
}

enum MoveKind {
    FollowOpenCode,
    SwitchWorktree { common_dir: Arc<Path> },
}

enum Backend {
    OpenCode(AgentServerCommand),
    Codex(Rc<dyn AgentConnection>),
}

struct Session {
    backend: Backend,
    id: acp_v2::SessionId,
    source: PathBuf,
}

impl Session {
    fn new(
        connection: Rc<dyn AgentConnection>,
        id: acp_v2::SessionId,
        paths: &PathList,
    ) -> Result<Self> {
        let [source] = paths.paths() else {
            bail!("Open one Git worktree root at a time")
        };
        if agent_servers::is_codex_agent(connection.agent_id().as_ref()) {
            ensure!(
                connection.telemetry_id().as_ref() == "@agentclientprotocol/codex-acp"
                    && connection.supports_load_session(),
                "Use the @agentclientprotocol/codex-acp adapter with session loading enabled"
            );
            return Ok(Self {
                backend: Backend::Codex(connection),
                id,
                source: source.clone(),
            });
        }
        ensure!(
            agent_servers::is_opencode_agent(&connection.telemetry_id()),
            "Only OpenCode and Codex threads can be moved"
        );
        let connection = connection
            .downcast::<agent_servers::AcpConnection>()
            .context("OpenCode ACP v1 is required")?;
        let command = connection
            .launch_command()
            .context("Missing OpenCode command")?;
        ensure!(
            command.args == ["acp"],
            "Configure OpenCode with the acp argument"
        );
        Ok(Self {
            backend: Backend::OpenCode(command.clone()),
            id,
            source: source.clone(),
        })
    }

    async fn choose_destination(
        &self,
        project: &Entity<Project>,
        panel: &WeakEntity<AgentPanel>,
        id: ThreadId,
        cx: &mut AsyncWindowContext,
    ) -> Result<Option<(Destination, MoveKind)>> {
        let current = match self.backend {
            Backend::OpenCode(_) => self.location(true, cx).await?,
            Backend::Codex(_) => self.source.clone(),
        };
        let displayed = panel.read_with(cx, |panel, cx| {
            ensure!(panel.movable_thread(cx)?.0 == id, "Active thread changed");
            anyhow::Ok(
                panel
                    .active_conversation_view()
                    .and_then(|view| view.read(cx).moved_directory())
                    .map(Path::to_owned),
            )
        })??;
        if let Some(directory) = &displayed {
            ensure!(
                directory == &current,
                "OpenCode moved again. Refresh the session location"
            );
        }
        let (destination, kind) = if current != self.source {
            let name = current
                .file_name()
                .unwrap_or(current.as_os_str())
                .to_string_lossy();
            let target = Destination {
                name: format!("Open in {name}").into(),
                branch: SharedString::default(),
                path: current,
            };
            let target = if displayed.is_some() {
                Some(target)
            } else {
                Self::pick_destination(vec![target], panel, id, cx).await?
            };
            (target, MoveKind::FollowOpenCode)
        } else {
            let repository = project
                .read_with(cx, |project, cx| project.active_repository(cx))
                .context("No Git repository")?;
            let common = repository.read_with(cx, |repo, _| {
                ensure!(
                    repo.work_directory_abs_path.as_ref() == self.source,
                    "Open the Git worktree root"
                );
                anyhow::Ok(repo.common_dir_abs_path.clone())
            })?;
            let worktrees = repository.update(cx, |repo, _| repo.worktrees()).await??;
            let targets = Destination::choices(&worktrees, &self.source);
            if targets.is_empty() {
                panel.update(cx, |panel, cx| {
                    AgentPanel::show_deferred_toast(
                        &panel.workspace,
                        "No other worktrees in this repository",
                        cx,
                    );
                })?;
                return Ok(None);
            }
            (
                Self::pick_destination(targets, panel, id, cx).await?,
                MoveKind::SwitchWorktree { common_dir: common },
            )
        };
        let Some(destination) = destination else {
            return Ok(None);
        };
        let path = destination.path.clone();
        ensure!(
            cx.background_spawn(async move { path.is_dir() }).await,
            "The selected worktree no longer exists"
        );
        Ok(Some((destination, kind)))
    }

    async fn pick_destination(
        targets: Vec<Destination>,
        panel: &WeakEntity<AgentPanel>,
        id: ThreadId,
        cx: &mut AsyncWindowContext,
    ) -> Result<Option<Destination>> {
        let (choice, receiver) = async_channel::bounded(1);
        let picker_id = panel.update_in(cx, |panel, window, cx| {
            ensure!(panel.movable_thread(cx)?.0 == id, "Active thread changed");
            let delegate = DestinationPicker {
                targets,
                matches: Vec::new(),
                selected: 0,
                choice,
            };
            let picker = cx.new(|cx| {
                Picker::uniform_list(delegate, window, cx)
                    .popover()
                    .initial_width(rems(20.))
                    .max_height(rems(22.))
                    .show_scrollbar(true)
                    .reopenable(false, cx)
            });
            window.focus(&picker.focus_handle(cx), cx);
            let picker_id = picker.entity_id();
            panel.move_picker = Some(picker);
            cx.notify();
            anyhow::Ok(picker_id)
        })??;
        let choice = receiver.recv().await;
        panel.update_in(cx, |panel, window, cx| {
            if let Some(picker) = panel
                .move_picker
                .take_if(|picker| picker.entity_id() == picker_id)
            {
                if picker.focus_handle(cx).contains_focused(window, cx) {
                    window.focus(&panel.focus_handle(cx), cx);
                }
                cx.notify();
            }
        })?;
        Ok(choice.ok())
    }

    async fn api(
        &self,
        destination: Option<&Path>,
        cx: &mut AsyncWindowContext,
    ) -> Result<Vec<u8>> {
        let Backend::OpenCode(server) = &self.backend else {
            bail!("OpenCode command unavailable")
        };
        let mut command = util::command::new_command(&server.path);
        command.current_dir(&self.source).kill_on_drop(true);
        if let Some(env) = &server.env {
            command.envs(env);
        }
        command
            .arg("api")
            .arg(if destination.is_some() {
                "session.move"
            } else {
                "session.get"
            })
            .arg("--param")
            .arg(format!("sessionID={}", self.id.0));
        if let Some(path) = destination {
            command.arg("--data").arg(serde_json::to_string(
                &serde_json::json!({"directory":path}),
            )?);
        }
        let output = futures::select! {
            result = command.output().fuse() => result.context("Could not run OpenCode")?,
            _ = cx.background_executor().timer(Duration::from_secs(20)).fuse() => bail!("OpenCode API timed out"),
        };
        ensure!(
            output.status.success(),
            "OpenCode API failed ({}): {}{}",
            output.status,
            String::from_utf8_lossy(&output.stderr),
            String::from_utf8_lossy(&output.stdout)
        );
        Ok(output.stdout)
    }

    async fn location(&self, require_idle: bool, cx: &mut AsyncWindowContext) -> Result<PathBuf> {
        let bytes = self.api(None, cx).await?;
        session_location(&bytes, &self.id.0, require_idle)
    }

    async fn relocate(
        &self,
        destination: &Path,
        kind: MoveKind,
        cx: &mut AsyncWindowContext,
    ) -> Result<()> {
        if let Backend::Codex(connection) = &self.backend {
            // Codex retains the writer lock after session/close. Reopen on this same
            // adapter with the destination project's cwd and a fresh history replay.
            let close = cx.update(|_, cx| {
                if let Some(v1) = connection
                    .clone()
                    .downcast::<agent_servers::AcpConnection>()
                {
                    v1.close_for_worktree_move(&self.id, cx)
                } else {
                    connection.clone().close_session(&self.id, cx)
                }
            })?;
            return futures::select! {
                result = close.fuse() => result.context("Could not close the Codex session"),
                _ = cx.background_executor().timer(Duration::from_secs(20)).fuse() => bail!("Closing the Codex session timed out"),
            };
        }
        let current = self.location(true, cx).await?;
        if current == destination {
            // Recover a move interrupted between OpenCode and the Zed metadata write.
            return Ok(());
        }
        ensure!(
            matches!(kind, MoveKind::SwitchWorktree { .. }) && current == self.source,
            "OpenCode already moved this session to {}",
            current.display()
        );
        // OpenCode 2.2 can acknowledge a queued move before the location changes.
        let result = self.api(Some(destination), cx).await;
        for attempt in 0..15 {
            let path = match self.location(true, cx).await {
                Ok(path) => path,
                Err(error) if attempt < 2 => {
                    log::warn!("Could not verify session location: {error:#}");
                    cx.background_executor().timer(Duration::from_millis(250)).await;
                    continue;
                }
                Err(error) => return Err(error.context("Could not verify the move. Check the session directory in OpenCode before continuing")),
            };
            if path == destination {
                if let Err(error) = result {
                    log::warn!("OpenCode confirmed the move despite a command error: {error:#}");
                }
                return Ok(());
            }
            ensure!(
                path == self.source,
                "Session moved elsewhere to {}",
                path.display()
            );
            if result.is_err() && attempt >= 2 {
                break;
            }
            cx.background_executor()
                .timer(Duration::from_millis(150))
                .await;
        }
        result?;
        bail!("OpenCode did not confirm the new working directory")
    }
}

fn session_location(bytes: &[u8], id: &str, require_idle: bool) -> Result<PathBuf> {
    #[derive(serde::Deserialize)]
    struct Response {
        data: SessionInfo,
    }
    #[derive(serde::Deserialize)]
    struct SessionInfo {
        id: String,
        time: Activity,
        location: Location,
    }
    #[derive(serde::Deserialize)]
    struct Activity {
        busy: Option<u64>,
        idle: Option<u64>,
    }
    #[derive(serde::Deserialize)]
    struct Location {
        directory: PathBuf,
    }

    let Response { data } = serde_json::from_slice(bytes)?;
    ensure!(data.id == id, "Unexpected OpenCode session ID");
    ensure!(
        !require_idle || data.time.busy <= data.time.idle,
        "OpenCode is still working"
    );
    ensure!(
        data.location.directory.is_absolute(),
        "Invalid session directory"
    );
    Ok(data.location.directory)
}

impl AgentPanel {
    fn movable_thread(&self, cx: &App) -> Result<(ThreadId, Session)> {
        let project = self.project.read(cx);
        ensure!(
            project.is_local() && !project.is_via_collab(),
            "Only local Git worktrees are supported"
        );
        let view = self
            .active_conversation_view()
            .context("Open an OpenCode or Codex thread first")?
            .read(cx);
        let paths = project.default_path_list(cx);
        let connection = connection(view, cx).context("Wait for the agent connection")?;
        let id = view
            .root_session_id
            .clone()
            .context("Open a saved OpenCode or Codex thread first")?;
        let session = Session::new(connection, id.clone(), &paths)?;
        ensure!(
            !matches!(session.backend, Backend::Codex(_)) || view.root_thread(cx).is_some(),
            "Load the Codex thread before moving it"
        );
        let idle = view.root_thread(cx).is_none_or(|thread| {
            let thread = thread.read(cx);
            thread.session_id() == &id
                && thread.work_dirs() == Some(&paths)
                && !thread.is_draft_thread()
                && thread.is_idle_for_retention()
                && !thread.is_observation_closed()
                && view
                    .root_thread_view()
                    .is_some_and(|view| !view.read(cx).has_queued_messages())
        });
        ensure!(
            idle && !view.has_saved_input()
                && !view.has_pending_selections()
                && self.editor_text(view.thread_id, cx).is_none(),
            "Finish the current request and send or clear pending input before moving"
        );
        let store = ThreadMetadataStore::global(cx);
        let metadata = store
            .read(cx)
            .entry(view.thread_id)
            .context("Thread is not saved")?;
        ensure!(
            metadata.session_link().is_some()
                && metadata.session_id.as_ref() == Some(&id)
                && metadata.folder_paths() == &paths,
            "Thread location has changed"
        );
        Ok((view.thread_id, session))
    }

    fn detach_for_move(
        &mut self,
        id: ThreadId,
        session: &Session,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Result<()> {
        let (current, active) = self.movable_thread(cx)?;
        ensure!(
            current == id
                && active.id == session.id
                && active.source == session.source
                && match (&active.backend, &session.backend) {
                    (Backend::OpenCode(a), Backend::OpenCode(b)) => a == b,
                    (Backend::Codex(a), Backend::Codex(b)) => Rc::ptr_eq(a, b),
                    _ => false,
                },
            "Active thread changed"
        );
        let view_id = self
            .active_conversation_view()
            .context("Thread closed")?
            .entity_id();
        ThreadMetadataStore::global(cx).update(cx, |store, _| store.begin_move(id, view_id))?;
        // set_base_view would retain the old session and allow it to be reused.
        self.base_view = BaseView::Uninitialized;
        self.refresh_base_view_subscriptions(window, cx);
        self.remove_retained_thread(&id);
        if self
            .draft_thread
            .as_ref()
            .is_some_and(|draft| draft.read(cx).thread_id == id)
        {
            self.draft_thread = None;
            self._draft_editor_observation = None;
        }
        self.serialize(cx);
        cx.emit(AgentPanelEvent::ActiveViewChanged);
        cx.notify();
        anyhow::Ok(())
    }

    pub fn move_thread_to_worktree(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let source = self.workspace.clone();
        let initial = self.movable_thread(cx);
        let project = self.project.clone();
        let multi = window.window_handle().downcast::<MultiWorkspace>();
        cx.spawn_in(window, async move |panel, cx| {
            let (id, session) = initial?;
            let source = source.upgrade().context("Workspace closed")?;
            let multi = multi.context("Missing workspace window")?;
            let Some((target, kind)) = session.choose_destination(&project, &panel, id, cx).await?
            else {
                return Ok(());
            };
            let destination = target.path;
            let paths = PathList::new(std::slice::from_ref(&destination));
            let target = if matches!(kind, MoveKind::FollowOpenCode) {
                multi
                    .update(cx, |multi, window, cx| {
                        multi.find_or_create_local_workspace(
                            paths.clone(),
                            None,
                            None,
                            workspace::OpenMode::Add,
                            None,
                            window,
                            cx,
                        )
                    })?
                    .await?
            } else {
                source
                    .update_in(cx, |workspace, window, cx| {
                        ensure!(
                            workspace.active_worktree_creation().label.is_none(),
                            "Worktree switch in progress"
                        );
                        Ok::<_, anyhow::Error>(
                            git_ui_core::worktree_service::switch_worktree_workspace(
                                workspace,
                                &zed_actions::SwitchWorktree {
                                    display_name: target.name.to_string(),
                                    path: destination.clone(),
                                },
                                window,
                                None,
                                cx,
                            ),
                        )
                    })??
                    .await?
            };
            let (target_panel, worktree_paths) = target.read_with(cx, |workspace, cx| {
                let project = workspace.project().read(cx);
                ensure!(
                    project.is_local()
                        && !project.is_via_collab()
                        && project.default_path_list(cx) == paths,
                    "The destination workspace changed"
                );
                if let MoveKind::SwitchWorktree { common_dir } = &kind {
                    ensure!(
                        project.active_repository(cx).is_some_and(|repo| {
                            let repo = repo.read(cx);
                            &repo.common_dir_abs_path == common_dir
                                && repo.work_directory_abs_path.as_ref() == destination
                        }),
                        "The destination must be a worktree of the same Git repository"
                    );
                }
                let panel = workspace
                    .panel::<AgentPanel>(cx)
                    .context("Missing destination agent panel")?;
                anyhow::Ok((panel, project.worktree_paths(cx)))
            })?;
            let store = cx.update(|_, cx| ThreadMetadataStore::global(cx))?;
            let source_panel = panel.upgrade().context("Source panel closed")?;
            if let Backend::Codex(connection) = &session.backend {
                let origin = source_panel.read_with(cx, |panel, _| panel.connection_store.clone());
                let receiver =
                    target_panel.read_with(cx, |panel, _| panel.connection_store.clone());
                ensure!(origin != receiver, "Already in this workspace");
                receiver.update(cx, |store, cx| {
                    store.share_session(origin.read(cx), session.id.clone(), connection)
                })?;
            }
            let source_thread = source_panel.update_in(cx, |panel, window, cx| {
                // Keep the thread alive until the explicit close is acknowledged.
                let thread = panel
                    .active_conversation_view()
                    .and_then(|view| view.read(cx).root_thread(cx));
                panel.detach_for_move(id, &session, window, cx)?;
                anyhow::Ok(thread)
            })??;

            // Reopen through session/load even on failure. If the move was committed
            // but its acknowledgement was lost, the old ACP view is no longer safe.
            let result = session.relocate(&destination, kind, cx).await;
            drop(source_thread);
            let (workspace, destination_panel, outcome) = match result {
                Ok(()) => {
                    let saved = store.update(cx, |store, cx| {
                        store.save_moved_thread(id, worktree_paths, cx)
                    });
                    let persisted = async { saved?.recv().await? }.await;
                    (
                        target,
                        target_panel,
                        persisted.context("Zed could not persist the new thread location"),
                    )
                }
                Err(error) => (source, source_panel, Err(error)),
            };
            let metadata = store
                .update(cx, |store, _| {
                    store.moving_threads.remove(&id);
                    store.entry(id).cloned()
                })
                .context("The moved thread is missing in Zed")?;
            multi.update(cx, |multi, window, cx| {
                multi.activate(workspace.clone(), None, window, cx);
                destination_panel.update(cx, |panel, cx| {
                    let agent = Agent::Custom {
                        id: metadata.agent_id.clone(),
                    };
                    if matches!(session.backend, Backend::OpenCode(_)) {
                        let server = agent.server(panel.fs.clone(), panel.thread_store.clone());
                        panel.connection_store.update(cx, |store, cx| {
                            store.restart_connection(agent.clone(), server, cx)
                        });
                    }
                    panel.load_agent_thread(
                        agent,
                        id,
                        Some(metadata.folder_paths().clone()),
                        metadata.title,
                        true,
                        AgentThreadSource::AgentPanel,
                        window,
                        cx,
                    );
                });
                workspace.update(cx, |workspace, cx| {
                    workspace.focus_panel::<AgentPanel>(window, cx);
                });
            })?;
            outcome
        })
        .detach_and_notify_err(self.workspace.clone(), window, cx);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn move_thread_filters_by_worktree_or_branch_and_keeps_the_exact_path() {
        let root = std::env::temp_dir();
        let tree = |path: &str, branch: &str| GitWorktree {
            path: root.join(path),
            is_main: path == "project",
            ref_name: Some(format!("refs/heads/{branch}").into()),
            sha: "1234567890".into(),
            is_bare: false,
        };
        let main = tree("project", "trunk");
        let source = tree("current", "current");
        let nested = tree("mobile/project", "fix/login");
        let other = tree("review", "review");
        let mut bare = tree("bare", "bare");
        bare.is_bare = true;
        let targets = Destination::choices(
            &[
                main.clone(),
                source.clone(),
                nested.clone(),
                other.clone(),
                bare,
            ],
            &source.path,
        );
        let mut picker = DestinationPicker {
            targets,
            matches: Vec::new(),
            selected: 0,
            choice: async_channel::bounded(1).0,
        };
        picker.filter("");
        assert_eq!(picker.match_count(), 3);
        assert!(
            picker
                .targets
                .iter()
                .all(|target| !target.name.contains('/'))
        );
        for (query, expected) in [
            ("TRUNK", &main),
            ("Mobile", &nested),
            (" login ", &nested),
            ("review", &other),
        ] {
            picker.filter(query);
            assert_eq!(picker.match_count(), 1);
            assert_eq!(
                picker.destination(0).map(|target| &target.path),
                Some(&expected.path)
            );
        }
        picker.filter("current");
        assert!(picker.destination(0).is_none());
    }

    #[test]
    fn move_thread_checks_identity_location_and_activity() {
        let path = std::env::temp_dir();
        let response = |time| {
            serde_json::json!({"data":{
                "id": "session", "location":{"directory":path}, "time":time
            }})
            .to_string()
        };
        let idle = response(serde_json::json!({"busy": 1, "idle": 2}));
        assert_eq!(
            session_location(idle.as_bytes(), "session", true).expect("idle session"),
            path
        );
        assert!(session_location(idle.as_bytes(), "other", true).is_err());
        let busy = response(serde_json::json!({"busy": 3, "idle": 1}));
        assert_eq!(
            session_location(busy.as_bytes(), "session", false).expect("busy session location"),
            path
        );
        assert!(session_location(busy.as_bytes(), "other", false).is_err());
        let relative = serde_json::json!({"data":{"id":"session","time":{},"location":{"directory":"relative"}}});
        assert!(session_location(relative.to_string().as_bytes(), "session", false).is_err());
        for time in [
            serde_json::json!({"busy": 3}),
            serde_json::json!({"busy": 3, "idle": 1}),
            serde_json::json!({"busy": "invalid"}),
        ] {
            assert!(session_location(response(time).as_bytes(), "session", true).is_err());
        }
        assert!(
            session_location(br#"{"data":{"id":"session","time":{}}}"#, "session", true).is_err()
        );
        assert!(session_location(b"not JSON", "session", true).is_err());
    }
}
