# Security

Do not include personal data, credentials, logs, recordings, contacts or production configuration in issue reports or commits. Use synthetic examples. Deploy only after auditing access controls, call routing, retention and failover.

Treat SIPIS binding/outbox, recovery state, CDRs, transcripts and recording files as private runtime data. Configure these components on an isolated host with scoped accounts and private state directories.
