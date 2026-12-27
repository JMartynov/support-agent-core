# saf-adapter-sdk

The only contract between the core and a helpdesk (T-04, ADR-012): `TicketSystemAdapter`, `AdapterCapabilities`,
canonical allowlist DTOs, typed errors, the ~2,000-token output cap, the plugin registry (`load_adapter`,
`list_adapters`, entry-point groups `saf.adapters` and `saf.sim_backends`), `FakeAdapter` and Conformance Suite v1.

Field reference: [docs/adapter-interface.md](../../docs/adapter-interface.md).
Plugin rules and compliance tests: [docs/adapter-plugins.md](../../docs/adapter-plugins.md).
