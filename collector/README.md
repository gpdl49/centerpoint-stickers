# Matrix sticker collector

The collector uses [matrix-nio with E2EE](https://matrix-nio.readthedocs.io/en/latest/nio.html) to read `m.sticker` events in explicitly allowlisted, joined rooms. Encrypted timeline events are decrypted using the collector device's Megolm store. Stickers can reference clear MXC media or a Matrix v2 encrypted `file`. matrix-nio checks the encrypted attachment digest before decrypting it.

The collector forwards PNG, JPEG and WebP up to 8 MiB, including animated WebP bytes without transcoding. The backend validates the images it accepts for moderation. GIF, SVG, Lottie, and media links other than MXC are unsupported. Bridge messages sent as ordinary `m.image` events are outside collection scope, along with text, sticker descriptions, and thumbnails.

Operate the collector only in rooms that have opted into sticker intake. Use rooms dedicated to original stickers that participants are authorized to submit. Candidate ingestion queues material for moderation and rights review before publication.

## Configuration

Supply these values through your deployment secret store or a private environment file outside the repository. The collector has no listening port.

| Environment variable | Value |
| --- | --- |
| `MATRIX_HOMESERVER` | HTTPS origin for a Matrix homeserver supporting authenticated media downloads |
| `MATRIX_USER_ID` | Fully qualified dedicated Matrix account |
| `MATRIX_DEVICE_ID` | Device ID bound to the collector's access token |
| `MATRIX_ACCESS_TOKEN` | Secret access token for that device |
| `MATRIX_ROOM_IDS` | Comma-separated immutable room IDs, with the Matrix account already joined |
| `COLLECTOR_BEARER_TOKEN` | Secret private intake bearer matching the backend's `MATRIX_CANDIDATE_TOKEN` |
| `COLLECTOR_API_URL` | Backend origin, default `https://stickers.vidur.xyz`. HTTP is accepted for a Kubernetes `*.svc.cluster.local` service or loopback. Use the private service when public ingress exposes only public routes. |
| `COLLECTOR_STATE_DIR` | Private, writable directory, default `/state` |
| `COLLECTOR_BACKFILL` | Literal `false` (default) or `true`. Enable `true` only after explicit approval to ingest accessible history. |

1. Provision a dedicated Matrix device login and securely capture its user ID, device ID and access token. Keep that login active. Use its device ID exclusively with this collector and keep its crypto store across restarts. Join approved rooms explicitly. The collector never auto-joins.
2. Mount persistent storage at `/state` with access for UID/GID `10001`. Keep one replica and use a recreate rollout. The mount holds the Matrix crypto store, sync and history cursors, pending work and deduplication records. Protect it and its backups as sensitive data. Keep credentials, room IDs, chat data, and key exports outside Git and the build context.
3. Provision the private candidate route with its dedicated bearer. In Centerpoint, use `http://stickers-api.stickers-system.svc.cluster.local:8080` as the API origin. Allow egress to the selected Matrix HTTPS origin and the API origin. The media request goes to the Matrix homeserver, including for remote MXC origins. Matrix or API redirects require configuration of a direct endpoint.
4. Leave the workload disabled until image pull and key sharing are verified in a dedicated test room with one original test sticker. The collector must be able to receive room keys. matrix-nio lacks cross-signing, and clients that require a cross-signed receiving device can withhold keys. Verify with the actual sending clients before activation.
5. For history, the device needs the corresponding older room keys in addition to homeserver visibility. With the collector stopped, you can seed the persistent store from an authorized, encrypted Matrix key export restricted to keys for approved rooms. Mount the export read-only and pass `--import-keys /keys/export` after the image name, using an interactive terminal for the passphrase. Start the normal process after the import exits. Keep the export outside the container image and Git.

The first sync normally establishes a live baseline. With history enabled, it also stages the initial timeline and pages backwards from each room's `prev_batch` until the homeserver ends pagination. Later limited syncs recover their bounded gaps from the preceding sync token in either mode. Restarts resume committed cursors. Each cursor advance and its queued events are committed together. Missing keys and transient requests are retried. When membership is lost, the collector drops unprocessed work for that room. Already-accepted candidates remain in backend moderation.

The checkpoint is scoped to the Matrix origin, account, device, allowlist, history mode and API origin. Use a fresh state directory for a changed scope. Preserve the same Matrix crypto store if reusing the same device, with both processes stopped while migrating it. Credential rotation for the same scope keeps the checkpoints. Back up state with the process stopped. The process exits on configuration or permanent auth errors. Logs contain operational outcomes without event content or IDs. Pending encrypted envelopes and media references can persist until their keys or service become available.

## Build and verify

Run the offline suite from the `collector` directory. The tests use loopback HTTP servers, generated Matrix events and original test pixels.

```fish
uv sync --locked --python 3.12
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked python -m unittest discover -v
docker build -t sticker-collector:local .
docker run --rm --network none sticker-collector:local --help
```

Pull request CI runs the suite and smoke-tests the `linux/amd64` image. Successful main-branch builds publish `ghcr.io/gpdl49/centerpoint-stickers-collector` with `:main` and `:sha-<full commit SHA>` tags. Use a published digest for deployment and provision registry pull access.

After provisioning the private configuration and writable state volume, the container can be started with the following command.

```fish
docker run --rm --env-file /secure/collector.env --mount source=collector-state,target=/state sticker-collector:local
```

## API boundary

The collector sends `POST /v1/internal/candidates` with exactly two multipart fields, `file` and `event_id`. The event ID is a stable SHA-256-derived identifier for retry deduplication. It sends the private ingest bearer in `Authorization`. The backend returns `202` for a newly queued candidate and `200` for a duplicate, so replay after an interrupted upload is safe. Keep the route on private ingress.

The public app contract at `https://stickers.vidur.xyz` is separate.

- `GET /v1/packs` returns the catalog shown below. Resolve relative media URLs against the API origin.
- `POST /v1/submissions` uses an operator-issued invite bearer and multipart fields `file`, `terms_accepted=true`, and `rights_confirmed=true`.
- `POST /v1/reports` takes JSON with `pack_id` and `reason`.
- Publisher blocking belongs to the app's local preferences. Apps can filter the catalog using the `publisher` field.

```json
{"packs":[{"id":"slug","name":"Title","publisher":"Centerpoint","version":"1","animated":false,"tray_url":"/media/icon.png","stickers":[{"id":"id","url":"/media/id.webp","emojis":["🙂"]}]}]}
```

## Release gates

Before activating collection, verify registry pull access and the published digest, the private candidate route and duplicate response, device authentication and key delivery using an isolated test room, and restart with the persistent volume. Obtain room approval and verify key availability before opting into history. A synthetic test run does not establish those deployment conditions.

Android and iOS still require physical-device validation with WhatsApp for pack installation, plus catalog, submission, reporting and local publisher blocking checks. Play Console and App Store Connect review and release are separate from collector image CI.
