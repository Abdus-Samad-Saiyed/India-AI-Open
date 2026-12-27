# Contributions and AI use

I’m Abdus Samad Saiyed. I chose the backend track to focus on order rules and concurrent dispatch. I decided how to build Tomato in stages.

## Decisions I owned

- **Save the order and dispatch job together.** I specified that marking an order ready and saving its dispatch job had to happen in the same database transaction. If the job cannot be saved, the order stays in its previous state. [Dispatch queue commit](https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/1fddc287721f0025d8fb8ed46d83977cc1173d9bb75166e464714f72a927200a)
- **Build the API first.** I asked for dummy responses so the evaluator routes and payloads could be checked early. I chose Django after discussing it with Codex. I put idempotent order creation first, then payment before acceptance, then dispatch. I asked for tests after each change. [Decision timeline](docs/DECISION_TIMELINE.md)
- **Keep the views simple.** I asked to remove the custom decorators so I could follow each request from validation to response. I also asked for a small test page for the delivery flow.
- **Test a real delivery on the public link.** I asked for Django, PostgreSQL, and the worker on one host. I claimed the Railway VM under my account and required a full test delivery through the public URL.
- **Choose extras I could demonstrate.** I approved route batching and rate limits after discussing the options with Codex. I chose the two-order demo, moving-rider simulator, and admin summary so a reviewer could see what dispatch does.

## Where Codex helped

I used Codex to discuss design options, write the application code and tests, and draft the docs. It recommended the PostgreSQL queue and server-sent events for tracking. Codex ran the PostgreSQL tests and simulator, set up Railway, and tested the full delivery after I claimed the VM.

## AI in the running app

In the app, the optional OpenAI integration picks a support tool. Django checks who can see the order and builds the answer from saved data. Codex implemented the integration and tested it with a mocked model response. The Railway test exercised the app’s built-in fallback.

[Architecture and trade-offs](ARCHITECTURE.md) · [Decision timeline](docs/DECISION_TIMELINE.md)
