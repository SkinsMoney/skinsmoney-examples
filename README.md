# SkinsMoney partner API examples

Run a hosted skin deposit and a withdrawal to a recipient without a SkinsMoney account. Each client talks to the same local HTTP sandbox. You can see what happens when an offer is declined, a delivery is reversed, or the same payment notification arrives twice.

**No live mode.** The clients connect only to `127.0.0.1`. All credentials, IDs and trade data are fixtures. The checkout URL is a placeholder. Nothing opens a browser, contacts Steam or a market, transfers skins, or moves money.

## Run offline

Start in this directory with Bash and Python 3.10+ including `sqlite3`. No package install is needed. For a single example, install only its additional runtime.

```sh
bash test.sh python  # Python alone
bash test.sh node    # Node.js 20+
bash test.sh php     # PHP CLI 8.1+ with allow_url_fopen enabled
bash test.sh go      # Go 1.20+
bash test.sh         # All four
```

Each command starts a local API on an available port, runs the client, then posts signed JSON to the shared [Python IPN collector](collector.py) using the order IDs the client printed. [The runner](sandbox.py) checks the status history, acknowledgements and SQLite rows. It stops both servers and removes the temporary inbox. A successful run ends with this line for each language:

```text
IPNs: 19 unique transitions. Tampering rejected, retries deduplicated, test events ignored.
```

## Follow a transaction

Open [Node.js](node/client.mjs), [PHP](php/client.php), [Python](python/client.py) or [Go](go/client.go). Each client calls `GET /v1/services` first and expects one ready service. The following paths are relative to `/v1/services/{service_uuid}`. The sandbox implements only the requests and response fields these examples need.

**Hosted deposit.** `POST /deposits` sets a USD 2.37 minimum. HTTP 201 returns `data.id` and `data.url`. Save the ID before sending the browser to that URL. A browser return doesn't establish payment. Read `GET /deposits/{id}?signature=…` with the Bearer token and the lowercase SHA-256 digest of `deposit_uuid|service_uuid|service_hash_key`. The example stays unpaid through `generated` and `waiting`. On `success`, the settled `end_value` is USD 2.85, not the minimum.

**Withdrawal.** This is a skin purchase for a recipient. Use a listing's `id` from `GET /buys/for-sale` as `itemId`, not its Steam `assetId`. `POST /buys` includes a USD `maxPrice`, `tradeUrl` and unique `custom`. HTTP 200 returns `buyId`, `steamOfferId` and `buyPrice`. Read `GET /buys/{buyId}` to check delivery. The fixture advances on each read and uses `custom` to select the scenario. The real API does neither.

| Scenario | Result |
| --- | --- |
| `success` | `0`, `3` and `1` stay pending. Only `2` means delivered. |
| `bad-url` | HTTP 422, `INVALID_TRADE_URL`. Ask the recipient to correct the URL. |
| `unavailable` | HTTP 400, `SKIN_UNAVAILABLE`. Refresh the listing before offering another item. |
| `decline` | Status `-6`. The recipient declined the offer. |
| `reversal` | `2` then `-13`. Check wallet activity for a seller reversal. |
| `buyer-reversal` | `2` then `-14`. Do not assume a refund. |

## Verify incoming notifications

The merchant receives POSTs at `/ipn/deposit` and `/ipn/buy` in this example. These are your routes, not SkinsMoney endpoints. `collector.py` removes only the top-level `signature`, preserves JSON field order and recursively visits values. It appends the service key, joins with `|`, computes plain SHA-256 over UTF-8, then compares hex digests in constant time. Don't use HMAC or hash the raw JSON.

- Deposits include `custom` and `redirectUrl` only when present. Test notifications are verified and acknowledged without recording a payment.
- Buys include all `data` values, even extra fields. `null` becomes an empty string. Keep `"0.160"` as written. Both `revertedAmount` and `reverted_amount` participate in the signature if present, but describe one amount.
- The collector checks the service, order and fixture amounts. It commits each distinct `(kind, transaction ID, status)` to SQLite before HTTP 200 with exactly `OK`. A retry with a new request ID or attempt doesn't create another row. A later reversal does. The tests also check altered values, wrong keys, missing or malformed signatures, an unrelated order and a storage failure.

## Adapt the flow to your backend

1. Read the [partner API docs](https://doc.skinsmoney.gg/). Port the relevant client calls to your server using `https://api.skinsmoney.gg`. Don't point the scenario loop at production. Keep the account Bearer token and service hash key separate in secret storage. Redact trade URLs, credentials and signed queries from logs.
2. Select your own service by ID and resolve its `nextSteps`. Store an order before creation and bind the returned ID to it. Choose the user's requested item and validated Trade URL, not the first listing. Keep Steam IDs as strings. Use decimal arithmetic for prices and enforce the approved cap. Use a unique `custom` of at most 36 characters per buy.
3. Check both HTTP status and `success`. After an uncertain purchase, look up the original `custom` with `GET /buys/status/many?fieldType=customId&id%5B%5D=…` before considering any retry. An empty result isn't proof of failure. Use bounded backoff instead of the immediate fixture reads and continue monitoring after delivery.
4. Use your HTTPS server, persistent order store and durable inbox. Replace the fixed item, amount and service checks with per-order checks. Verify numeric formatting against sender samples. Configure both IPN URLs in the panel and check `POST /test-ipn` separately with `{"type":"deposit"}` and `{"type":"buy"}`. Neither test should move funds.
5. Reconcile verified notifications with current API state before applying effects. Handle stale and out-of-order events. Match `tradedValue` and `currency` to the successful deposit. Never credit test-mode transactions. Apply credits, deliveries and compensating entries atomically and only once. The sample records events only, not balances or a production ledger.
