# Live state

Epic issue: [GMM-3](https://github.com/FilipeOliveira94/governed-metrics-mcp/issues/3) · Slug: `live-state`
Its issues are the epic issue's sub-issues on GitHub; this doc does not list them.

## Definition

Current alert state per zone from the Kafka stream, with its age.

## Decisions

None yet. The live store (PostgreSQL or Valkey) is decided when v0.2 starts.

## Reports

None yet.

## User feedback

None yet.

## Contributing factors

- ODP's streaming stage (ODP-98 merged, ODP-99 in progress) and the `bioguardia.telemetry.alerts.v1` topic.
- Late events up to 12 hours, duplicates and producer restarts are normal in the stream.

## Limitations

- Alerts only: raw readings are uncalibrated. `human presence` alerts are excluded.

## Risks

- Reporting a zone as clear when the consumer is behind: the answer must carry its age.
