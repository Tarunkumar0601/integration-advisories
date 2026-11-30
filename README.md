# integration-advisories

The provider catalog used by [integration-watch](https://github.com/Tarunkumar0601/integration-watcher-core).
For each provider (Stripe, Razorpay, Braintree, GoCardless, PayPal, Paytm, Paymob, M-Pesa,
Shopify, Amazon SP-API, WooCommerce) it lists two things:

- **`packages`**: the official SDK in each ecosystem (PyPI, npm, Packagist, Maven, RubyGems,
  NuGet, Go), with `latest`, an optional `min_supported`, and a `deprecated` flag.
- **`apis`**: rules for finding which API version or endpoint code calls, and whether it's
  current:
  - `version_patterns`: regexes with one capture group, matched against source text.
  - `endpoints`: fixed endpoint regexes, each with a status (`current`, `supported`,
    `deprecated` or `sunset`).
  - `sdk_pins`: where an installed SDK stores its default API version.
  - `lifecycle`:
    - `listed`: use the `versions` list.
    - `latest-only`: every version is supported, and only the newest is current.
    - `quarterly-dated`: Shopify-style versions, each supported for N months.
  - `context`: only files that mention this text are scanned, which avoids generic matches.

Raw URL used by clients:
`https://raw.githubusercontent.com/Tarunkumar0601/integration-advisories/main/catalog.json`

## How it stays current

- **`watcher/update_latest.py`** runs daily from `.github/workflows/update.yml`. It's
  standard-library Python only. It:
  - reads `latest` for every package from its registry, including new Go major module paths;
  - reads API `latest` values from `latest_source`;
  - hashes the `watch_urls` docs pages.
- **Output:** one PR with the refreshed versions, plus an issue for each new major SDK
  version or changed docs page.
- **Triage:** a person handles each issue and edits `min_supported`, `versions` or
  `endpoints` by PR. The bot never writes deprecation data.

Running locally:

```bash
python -I watcher/update_latest.py --dry-run      # show what would change
python -I watcher/update_latest.py                # write catalog.json + state.json
python -m pytest -q watcher/tests
```

## Adding a provider

Add an entry under `providers`, run the watcher to fill `latest` (it also checks that every
package name exists), then run
`integration-watch catalog list --catalog catalog.json`, which validates the file.
