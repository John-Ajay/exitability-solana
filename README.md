# Exitability — Solana wallet intelligence

An intro page welcomes visitors, then links into two focused tools: a wallet liquidity report with CoinGecko market data and read-only Jupiter route quotes, plus a separate airdrop intelligence page with bounded parsed-history scans and a link to Jupiter's official eligibility checker.

## Run locally

Python 3.10+ is required. Install the Flask dependency, then set the environment variables in your terminal. The server reads process environment variables; it does not load a `.env` file automatically.

```powershell
$env:COINGECKO_API_KEY = "your_analyst_api_key"
$env:JUPITER_API_KEY = "your_jupiter_api_key" # optional; raises quote rate limits
$env:SOLANA_RPC_URL = "your_helius_or_other_https_rpc_url"
$env:HELIUS_API_KEY = "your_helius_api_key" # optional if api-key is already in SOLANA_RPC_URL
python -m pip install -r requirements.txt
python server.py
```

Then open <http://127.0.0.1:8769> for the intro page. Choose **Open Liquidity Explorer** to enter the existing wallet analysis. CoinGecko and Jupiter keys stay on the server and are never sent to the browser. Do not commit real keys.

## Deploy on Vercel

The app uses Flask for its Python backend and serves the three HTML pages and `/api/*` endpoints from Vercel Functions. Add `COINGECKO_API_KEY`, `JUPITER_API_KEY`, `SOLANA_RPC_URL`, and `HELIUS_API_KEY` in the Vercel project's Environment Variables, then deploy the repository. Vercel Functions do not use Render's always-idle web service model, though serverless functions can still have occasional startup latency. Keep the same variables configured on Render if both deployments are in use.

## How CoinGecko API is used

The backend requests CoinGecko API's Solana on-chain token endpoint with `include=top_pools` for wallet token mints. Its response supplies token names and symbols, USD price, 24-hour volume, reserve data, and top-pool details. The app uses those fields to estimate priced holdings and show pool liquidity and volume context. These market values and volume-based scenarios are estimates, not executable sale amounts. See [Token Data by Token Addresses](https://docs.coingecko.com/reference/tokens-data-contract-addresses).

## How Solana is used

The app reads public Solana mainnet account data. The liquidity page calls `getBalance` for SOL and `getTokenAccountsByOwner` for both the original SPL Token Program and Token-2022. The backend proxies those read-only requests through `SOLANA_RPC_URL` (the public mainnet RPC is the default). The app does not connect to a wallet, request a signature, submit a transaction, or move funds.

The separate `/airdrops.html` page can request up to three pages of 100 parsed transactions for a selected 1, 3, or 5 year window using Helius' parsed address history endpoint. Set `HELIUS_API_KEY`, or use a Helius `SOLANA_RPC_URL` that already contains its `api-key` query parameter. Helius access is required for this page; if it is unavailable, liquidity analysis continues to work. The scan summarizes protocol names and incoming token transfers in the returned sample. It is bounded to 300 records per scan to control RPC usage. See [Helius transaction history documentation](https://www.helius.dev/docs/api-reference/enhanced-transactions/gettransactionsbyaddress).

Activity and eligibility are deliberately separate. On-chain history may show protocol interactions or incoming tokens, but it cannot by itself prove an incoming transfer was an airdrop, reveal every historical snapshot, or confirm an allocation. The page links to [Jupiter's official Airdrop Checker](https://jup.ag/portfolio/airdrop-checker) for its curated eligibility, claim, and expiry statuses. Jupiter notes that its checker does not cover every Solana airdrop. CoinGecko and Jupiter swap quotes are not airdrop eligibility sources.

## Data flow

1. The browser sends a public wallet address to the same-origin backend, which proxies only the required read-only Solana RPC methods.
2. The browser sends discovered token mint addresses to the backend.
3. The backend calls CoinGecko API for token market data and top pools, then returns the matching data to the browser.
4. The browser calculates balance × price for a labeled spot estimate and shows token-level scenarios at 5%, 10%, and 20% of reported 24-hour token volume.

Native SOL is priced using the wrapped SOL mint. If the public Solana RPC blocks or rate-limits the service, set `SOLANA_RPC_URL` to a provider's HTTPS endpoint.

## Read-only Jupiter quotes

Each holding row can request quotes for 25%, 50%, and 100% of that token balance to USDC. Zero balances do not show a quote action, and USDC holdings are marked as already being in the quote currency. When Jupiter cannot find a route for a token and amount, the app shows a plain-language no-route message instead of its raw HTTP 400. The backend calls Jupiter Swap API V2 GET /order without a taker, so it gets quote data only and no transaction to sign. Jupiter keyless calls are rate-limited; three quote sizes may take several seconds. Set JUPITER_API_KEY locally for a higher API limit. Quotes are estimates and are never executed by this app.

The quote-to-spot difference compares Jupiter's quoted USDC output with CoinGecko's spot valuation for the same amount. It includes routing, fees, and quote timing, so it should not be interpreted as a pure price-impact figure.

## Price trends and P&L confidence

Priced holdings have a **Chart trend** action with 7, 30, and 90 day views. The backend requests CoinGecko's on-chain token OHLCV data for Solana and keeps the API key server-side. The chart plots daily USD closing prices and reports the change over the selected window. A missing chart is shown as unavailable when CoinGecko has no history for a token. The API documents token-address OHLCV as available on Analyst plans and above: [CoinGecko OHLCV data](https://www.coingecko.com/en/api/ohlc-data).

The wallet P&L confidence panel reports priced asset and successful Jupiter quote coverage, and can scan the same bounded Helius history for swap-labeled activity and incoming transfers. It does not claim exact realized or unrealized P&L: a 300-transaction scan cannot prove complete acquisition lots, external-wallet provenance, or the historical price for every transfer. The panel explains this missing-basis limit instead of treating current value or a route quote as profit.

## Portfolio report

After loading a wallet, **Download report** saves a standalone HTML file locally. It contains the wallet snapshot, priced-asset coverage, concentration indicator, token balances and values, top-pool depth and 24-hour volume, plus any Jupiter quote-only results requested during the current session. The report is generated in the browser; it is not uploaded or shared. Volume-based exit estimates remain heuristics and are intentionally labeled as such in the app.

## Built during the hackathon

Exitability was built for the Long Tail hackathon. The hackathon work includes read-only Solana wallet discovery, CoinGecko API token, pool and OHLCV enrichment, liquidity and volume context, selectable price trend charts, a bounded P&L evidence and confidence view, Jupiter quote-only comparisons, and the downloadable local report.

## Screenshots

The screenshots below show the intro page, the liquidity explorer with a wallet analysis, token holdings and quote controls, and the Airdrop Intelligence activity report.

### Intro page

![Exitability intro page](01-intro.png)

### Liquidity analysis

![Liquidity explorer with wallet analysis](02-liquidity-analysis.png)

### Holdings and Jupiter quotes

![Wallet holdings, pool depth, and Jupiter quote controls](03-holdings-and-quotes.png)

### Airdrop Intelligence report

![Parsed wallet activity and airdrop intelligence results](04-airdrop-activity.png)


## Demo video
[Watch the 2:47 demo](https://youtu.be/b282_YKIsaM) (Unlisted)

## Hackathon additions (from 1 Dec)

Added CoinGecko on-chain price trend charts and a wallet P&L evidence and confidence panel using bounded Helius activity history.
