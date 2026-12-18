use crate::thread_metadata_store::ThreadId;
use acp_thread::{AcpThreadEvent, AgentThreadEntry, AssistantMessageChunk, MessageIdentity};
use agent_client_protocol::v2::schema::StopReason;
use chrono::{DateTime, Local, Utc};
use collections::HashMap;
use db::kvp::KeyValueStore;
use gpui::{App, Task};
use serde::{Deserialize, Serialize};
use std::hash::{DefaultHasher, Hash, Hasher};
use std::time::{Duration, Instant};
use util::{ResultExt as _, time::duration_alt_display};

const NAMESPACE: &str = "agent_message_times";

#[derive(Clone, Copy, Serialize, Deserialize)]
pub(crate) struct Times {
    pub sent: DateTime<Utc>,
    pub answer: Option<(DateTime<Utc>, Duration)>,
}

struct Pending {
    first_entry: usize,
    sent: DateTime<Utc>,
    started: Instant,
    provisional_key: Option<String>,
}

impl Pending {
    fn question_index(&self, entries: &[AgentThreadEntry]) -> Option<usize> {
        entries
            .iter()
            .enumerate()
            .skip(self.first_entry)
            .find_map(|(index, entry)| entry.user_message().map(|_| index))
    }
}

#[derive(Default)]
pub(crate) struct MessageTimes {
    stored: HashMap<String, Times>,
    pending: Option<Pending>,
}

impl MessageTimes {
    pub fn load(thread_id: ThreadId, cx: &App) -> Self {
        let stored = KeyValueStore::global(cx)
            .scoped(NAMESPACE)
            .read(&thread_id.to_key_string())
            .log_err()
            .flatten()
            .and_then(|value| serde_json::from_str(&value).log_err())
            .unwrap_or_default();
        Self {
            stored,
            pending: None,
        }
    }

    pub fn start(&mut self, first_entry: usize) {
        self.pending = Some(Pending {
            first_entry,
            sent: Utc::now(),
            started: Instant::now(),
            provisional_key: None,
        });
    }

    pub fn get(&self, entries: &[AgentThreadEntry], index: usize) -> Option<Times> {
        if let Some(pending) = &self.pending
            && index >= pending.first_entry
            && pending.question_index(entries) == Some(index)
        {
            return Some(Times {
                sent: pending.sent,
                answer: None,
            });
        }
        if self.stored.is_empty() {
            return None;
        }
        let key = message_key(entries, index)?;
        if let Some(times) = self.stored.get(&key) {
            return Some(*times);
        }
        // A restart while the agent was running may precede the first response ID.
        if key.starts_with("reply:") {
            return self
                .stored
                .get(&legacy_key(entries, index)?)
                .filter(|times| times.answer.is_none())
                .copied();
        }
        None
    }

    pub fn observe(&mut self, event: &AcpThreadEvent, entries: &[AgentThreadEntry]) -> bool {
        let Some(pending) = self.pending.as_mut() else {
            return false;
        };
        if matches!(event, AcpThreadEvent::NewEntry) && pending.provisional_key.is_none() {
            let Some(key) = pending
                .question_index(entries)
                .and_then(|index| message_key(entries, index))
            else {
                return false;
            };
            pending.provisional_key = Some(key.clone());
            self.stored.insert(
                key,
                Times {
                    sent: pending.sent,
                    answer: None,
                },
            );
            return true;
        }
        let completed = match event {
            AcpThreadEvent::Stopped { stop_reason, .. } => !matches!(
                stop_reason,
                Some(StopReason::Cancelled | StopReason::Error(_))
            ),
            AcpThreadEvent::ConnectionLost | AcpThreadEvent::Error | AcpThreadEvent::Refusal => {
                false
            }
            _ => return false,
        };
        let times = Times {
            sent: pending.sent,
            answer: completed.then(|| (Utc::now(), pending.started.elapsed())),
        };
        let key = pending
            .question_index(entries)
            .and_then(|index| message_key(entries, index));
        let provisional = pending.provisional_key.take();
        self.pending = None;
        let Some(key) = key else { return false };
        if let Some(old) = provisional {
            self.stored.remove(&old);
        }
        self.stored.insert(key, times);
        true
    }

    pub fn save(&self, thread_id: ThreadId, cx: &App) -> Task<anyhow::Result<()>> {
        let db = KeyValueStore::global(cx);
        let value = serde_json::to_string(&self.stored);
        cx.spawn(async move |_| {
            db.scoped(NAMESPACE)
                .write(thread_id.to_key_string(), value?)
                .await
        })
    }
}

pub(crate) fn delete(thread_id: ThreadId, cx: &App) -> Task<anyhow::Result<()>> {
    let db = KeyValueStore::global(cx);
    cx.spawn(async move |_| db.scoped(NAMESPACE).delete(thread_id.to_key_string()).await)
}

fn message_key(entries: &[AgentThreadEntry], index: usize) -> Option<String> {
    let message = entries.get(index)?.user_message()?;
    if let MessageIdentity::Keyed(id) = &message.identity {
        return Some(format!("user:{id}"));
    }

    // ACP v1 adds an optimistic question without an ID. OpenCode supplies its
    // real ID only on replay, but keeps the response ID across both views.
    let response_id = entries
        .iter()
        .skip(index + 1)
        .take_while(|entry| entry.user_message().is_none())
        .filter_map(|entry| match entry {
            AgentThreadEntry::AssistantMessage(message) => Some(&message.chunks),
            _ => None,
        })
        .flatten()
        .find_map(|chunk| match chunk {
            AssistantMessageChunk::Message {
                identity: MessageIdentity::Legacy(Some(id)),
                ..
            } => Some(id),
            _ => None,
        });
    if let Some(id) = response_id {
        return Some(format!("reply:{id}"));
    }

    legacy_key(entries, index)
}

fn legacy_key(entries: &[AgentThreadEntry], index: usize) -> Option<String> {
    let message = entries.get(index)?.user_message()?;
    // Without an ID, require both the same question and the same transcript
    // position. Never persist the prompt itself or match by position alone.
    let mut hasher = DefaultHasher::new();
    for block in message.content.source_blocks() {
        if let agent_client_protocol::v2::schema::ContentBlock::Text(text) = block {
            text.text.hash(&mut hasher);
        } else {
            return None;
        }
    }
    let ordinal = entries
        .iter()
        .take(index)
        .filter(|entry| entry.user_message().is_some())
        .count();
    Some(format!("legacy:{ordinal}:{:x}", hasher.finish()))
}

pub(crate) fn labels(time: DateTime<Utc>, duration: Option<Duration>) -> (String, String) {
    let local = time.with_timezone(&Local);
    let mut label = local.format("%H:%M:%S").to_string();
    if let Some(duration) = duration {
        label.push_str(" · ");
        if duration < Duration::from_secs(1) {
            label.push_str("<1s");
        } else {
            label.push_str(&duration_alt_display(duration));
        }
    }
    (label, local.format("%Y-%m-%d %H:%M:%S %:z").to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use acp_thread::{AssistantMessage, MessageContent, UserMessage};
    use agent_client_protocol::{v1::schema as v1, v2::schema as v2};
    use gpui::TestAppContext;
    use language::LanguageRegistry;
    use std::sync::Arc;
    use util::paths::PathStyle;

    fn question(text: &str, identity: MessageIdentity, cx: &mut App) -> AgentThreadEntry {
        AgentThreadEntry::UserMessage(UserMessage {
            identity,
            meta: None,
            client_id: None,
            is_optimistic: false,
            content: MessageContent::new(
                v2::ContentBlock::Text(v2::TextContent::new(text.to_owned())),
                &Arc::new(LanguageRegistry::test(cx.background_executor().clone())),
                PathStyle::local(),
                cx,
            ),
            indented: false,
        })
    }

    fn reply(id: &str) -> AgentThreadEntry {
        AgentThreadEntry::AssistantMessage(AssistantMessage {
            chunks: vec![AssistantMessageChunk::Message {
                identity: MessageIdentity::Legacy(Some(v1::MessageId::new(id.to_owned()))),
                meta: None,
                block: MessageContent::default(),
            }],
            indented: false,
            is_subagent_output: false,
        })
    }

    fn stopped(stop_reason: Option<StopReason>) -> AcpThreadEvent {
        AcpThreadEvent::Stopped {
            activity_generation: 1,
            activity_duration: None,
            stop_reason,
        }
    }

    #[gpui::test]
    async fn legacy_question_survives_replay_with_a_new_user_id(cx: &mut TestAppContext) {
        cx.update(|cx| cx.set_global(db::AppDatabase::test_new()));
        let mut entries = cx.update(|cx| {
            vec![
                question("private prompt", MessageIdentity::Legacy(None), cx),
                reply("a"),
            ]
        });
        let id = ThreadId::new();
        let mut times = MessageTimes::default();
        assert!(!times.observe(&stopped(None), &entries));
        assert!(times.get(&entries, 0).is_none());
        times.start(0);
        let question_only = entries.get(..1).expect("question");
        assert!(times.observe(&AcpThreadEvent::NewEntry, question_only));
        assert!(!times.observe(&AcpThreadEvent::NewEntry, &entries));
        let sent = times.get(&entries, 0).expect("live question").sent;
        cx.update(|cx| times.save(id, cx))
            .await
            .expect("save while running");
        let live = cx.update(|cx| MessageTimes::load(id, cx));
        let pending = live.get(&entries, 0).expect("saved while running");
        assert_eq!(sent, pending.sent);
        assert!(pending.answer.is_none());
        assert!(times.observe(&stopped(None), &entries));
        let answer = times.get(&entries, 0).expect("finished").answer;
        assert!(answer.is_some());
        assert_eq!(times.stored.len(), 1);
        assert!(!times.observe(&stopped(None), &entries));
        cx.update(|cx| times.save(id, cx)).await.expect("save");
        let store = cx.update(|cx| KeyValueStore::global(cx));
        let raw = store
            .scoped(NAMESPACE)
            .read(&id.to_key_string())
            .expect("read")
            .expect("timing");
        assert!(!raw.contains("private prompt"));
        let replay = cx.update(|cx| MessageTimes::load(id, cx));
        if let Some(AgentThreadEntry::UserMessage(user)) = entries.first_mut() {
            user.identity = MessageIdentity::Legacy(Some(v1::MessageId::new("replayed")));
        }
        let restored = replay.get(&entries, 0).expect("restored");
        assert_eq!(restored.sent, sent);
        assert_eq!(restored.answer, answer);
        cx.update(|cx| delete(id, cx)).await.expect("delete");
        assert!(
            cx.update(|cx| MessageTimes::load(id, cx))
                .get(&entries, 0)
                .is_none()
        );
    }

    #[gpui::test]
    fn keyed_messages_and_cancellations_do_not_retime_history(cx: &mut App) {
        let entries = [
            question("again", MessageIdentity::Keyed(v2::MessageId::new("a")), cx),
            question("again", MessageIdentity::Keyed(v2::MessageId::new("b")), cx),
        ];
        let mut times = MessageTimes::default();
        times.start(1);
        assert!(times.get(&entries, 0).is_none());
        assert!(!times.observe(&AcpThreadEvent::StatusChanged, &entries));
        assert!(times.observe(&stopped(Some(StopReason::Cancelled)), &entries));
        assert!(times.get(&entries, 0).is_none());
        assert!(times.get(&entries, 1).expect("sent").answer.is_none());
        assert!(!times.observe(&stopped(None), &entries));
        assert!(
            times
                .get(&entries, 1)
                .expect("still cancelled")
                .answer
                .is_none()
        );
    }

    #[gpui::test]
    fn idless_prompts_require_text_and_position(cx: &mut App) {
        let entries = [
            question("again", MessageIdentity::Legacy(None), cx),
            question("again", MessageIdentity::Legacy(None), cx),
        ];
        let mut times = MessageTimes::default();
        times.start(1);
        assert!(times.observe(&stopped(None), &entries));
        assert!(times.get(&entries, 0).is_none());
        assert!(times.get(&entries, 1).is_some());
        let changed = [
            question("again", MessageIdentity::Legacy(None), cx),
            question("changed", MessageIdentity::Legacy(None), cx),
        ];
        assert!(times.get(&changed, 1).is_none());
    }

    #[test]
    fn local_labels_keep_full_date_and_short_durations() {
        let time = Utc::now();
        let (question, tooltip) = labels(time, None);
        assert_eq!(question.len(), 8);
        assert!(tooltip.contains(&question));
        assert!(tooltip.contains(&time.with_timezone(&Local).format("%Y-%m-%d").to_string()));
        assert_eq!(
            labels(time, Some(Duration::from_secs(102))).0,
            format!("{question} · 1m 42s")
        );
        assert_eq!(
            labels(time, Some(Duration::from_millis(10))).0,
            format!("{question} · <1s")
        );
    }
}
