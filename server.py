"""Small local proxy that keeps the CoinGecko API key out of the browser."""
import json
import io
import os
import re
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen
from flask import Flask, Response, request, send_from_directory

ROOT = Path(__file__).resolve().parent
PUBLIC_ROOT = ROOT
BASE58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
AMOUNT = re.compile(r"^[0-9]{1,40}$")
JUPITER_LOCK = threading.Lock()
LAST_JUPITER_CALL = 0.0
SOLANA_RPC_METHODS = {"getBalance", "getTokenAccountsByOwner"}
DEFAULT_SOLANA_RPC_URL = "https://api.mainnet.solana.com"
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 25000


class Handler:
    def _json(self, status, payload):
        return Response(
            json.dumps(payload),
            status=status,
            content_type="application/json; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    def do_POST(self):
        if self.path == "/api/solana/rpc":
            return self.solana_rpc()
        if self.path == "/api/jupiter/quotes":
            return self.jupiter_quotes()
        if self.path == "/api/solana/history":
            return self.solana_history()
        if self.path == "/api/coingecko/ohlcv":
            return self.coingecko_ohlcv()
        if self.path != "/api/coingecko/tokens":
            return self._json(404, {"error": "Not found"})
        key = os.environ.get("COINGECKO_API_KEY", "").strip()
        if not key:
            return self._json(503, {"error": "Set COINGECKO_API_KEY in the server environment to enable CoinGecko market data."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 20000:
                return self._json(400, {"error": "Invalid request size."})
            payload = json.loads(self.rfile.read(length))
            addresses = payload.get("addresses", [])
            if not isinstance(addresses, list) or not addresses or len(addresses) > 50:
                return self._json(400, {"error": "Provide between 1 and 50 token addresses."})
            if any(not isinstance(a, str) or not BASE58.fullmatch(a) for a in addresses):
                return self._json(400, {"error": "One or more token addresses are invalid."})
            joined = quote(",".join(dict.fromkeys(addresses)), safe=",")
            url = f"https://pro-api.coingecko.com/api/v3/onchain/networks/solana/tokens/multi/{joined}?include=top_pools"
            request = Request(url, headers={"x-cg-pro-api-key": key, "Accept": "application/json"})
            with urlopen(request, timeout=20) as response:
                data = json.loads(response.read())
            return self._json(200, data)
        except HTTPError as exc:
            try:
                detail = json.loads(exc.read()).get("error", "CoinGecko request failed.")
            except Exception:
                detail = "CoinGecko request failed. Check the API key and plan access."
            return self._json(exc.code if 400 <= exc.code < 500 else 502, {"error": str(detail)})
        except (URLError, TimeoutError):
            return self._json(502, {"error": "Could not reach CoinGecko. Try again shortly."})
        except (ValueError, TypeError, KeyError):
            return self._json(400, {"error": "Invalid request."})

    def coingecko_ohlcv(self):
        key = os.environ.get("COINGECKO_API_KEY", "").strip()
        if not key:
            return self._json(503, {"error": "Set COINGECKO_API_KEY in the server environment to enable CoinGecko charts."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 2000:
                return self._json(400, {"error": "Invalid chart request size."})
            payload = json.loads(self.rfile.read(length))
            address = payload.get("address")
            days = payload.get("days", 30)
            if not isinstance(address, str) or not BASE58.fullmatch(address):
                return self._json(400, {"error": "Invalid token mint."})
            if days not in (7, 30, 90):
                return self._json(400, {"error": "Choose a chart range of 7, 30, or 90 days."})
            params = urlencode({"aggregate": 1, "limit": days, "currency": "usd"})
            url = f"https://pro-api.coingecko.com/api/v3/onchain/networks/solana/tokens/{quote(address, safe='')}/ohlcv/day?{params}"
            upstream = Request(url, headers={"x-cg-pro-api-key": key, "Accept": "application/json"})
            with urlopen(upstream, timeout=25) as response:
                data = json.loads(response.read())
            return self._json(200, data)
        except HTTPError as exc:
            if exc.code == 404:
                return self._json(404, {"error": "CoinGecko has no on-chain price history for this token."})
            try:
                detail = json.loads(exc.read()).get("error", "CoinGecko chart request failed.")
            except Exception:
                detail = "CoinGecko chart request failed. Check API plan access and try again."
            return self._json(exc.code if 400 <= exc.code < 500 else 502, {"error": str(detail)})
        except (URLError, TimeoutError):
            return self._json(502, {"error": "Could not reach CoinGecko chart data. Try again shortly."})
        except (ValueError, TypeError, KeyError):
            return self._json(400, {"error": "Invalid chart request."})

    def solana_rpc(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 16000:
                return self._json(400, {"error": "Invalid Solana RPC request size."})
            payload = json.loads(self.rfile.read(length))
            method = payload.get("method")
            params = payload.get("params")
            if method not in SOLANA_RPC_METHODS or not isinstance(params, list):
                return self._json(400, {"error": "Unsupported Solana RPC method."})

            rpc_url = os.environ.get("SOLANA_RPC_URL", DEFAULT_SOLANA_RPC_URL).strip()
            if not rpc_url.startswith("https://"):
                return self._json(500, {"error": "SOLANA_RPC_URL must use HTTPS."})
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
            request = Request(rpc_url, data=body, method="POST", headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "Exitability/1.0",
            })
            with urlopen(request, timeout=25) as response:
                data = json.loads(response.read())
            if not isinstance(data, dict):
                return self._json(502, {"error": "Solana RPC returned an invalid response."})
            return self._json(200, data)
        except HTTPError as exc:
            if exc.code == 403:
                detail = "The configured Solana RPC blocked this request. Set SOLANA_RPC_URL to an RPC provider endpoint that allows your app."
            elif exc.code == 429:
                detail = "The configured Solana RPC is rate-limiting requests. Try again shortly or use a provider endpoint."
            else:
                detail = f"The configured Solana RPC returned HTTP {exc.code}."
            return self._json(exc.code if 400 <= exc.code < 500 else 502, {"error": detail})
        except (URLError, TimeoutError):
            return self._json(502, {"error": "Could not reach the configured Solana RPC. Try again shortly."})
        except (ValueError, TypeError, KeyError):
            return self._json(400, {"error": "Invalid Solana RPC request."})

    def solana_history(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 2000:
                return self._json(400, {"error": "Invalid wallet history request."})
            payload = json.loads(self.rfile.read(length))
            address = payload.get("address")
            years = payload.get("years", 5)
            if not isinstance(address, str) or not BASE58.fullmatch(address):
                return self._json(400, {"error": "Enter a valid Solana wallet address."})
            if years not in (1, 3, 5):
                return self._json(400, {"error": "Choose a history window of 1, 3, or 5 years."})

            # Helius' Parsed Events address-history endpoint supports paginated history.
            # Keep this bounded to 3 x 100 records per request to protect credits.
            rpc_url = os.environ.get("SOLANA_RPC_URL", "").strip()
            if "helius" not in rpc_url.lower():
                return self._json(503, {"error": "Historical activity needs a Helius RPC URL in SOLANA_RPC_URL. Current balance and market analysis still work without it."})
            api_key = os.environ.get("HELIUS_API_KEY", "").strip()
            if not api_key:
                api_key = parse_qs(urlparse(rpc_url).query).get("api-key", [""])[0].strip()
            if not api_key:
                return self._json(503, {"error": "Historical activity needs a Helius API key. Add HELIUS_API_KEY to the server environment or use a Helius RPC URL that includes its api-key query parameter."})

            cutoff = int(time.time()) - years * 365 * 24 * 60 * 60
            transactions = []
            pagination_token = None
            truncated = False
            for _ in range(3):
                params = {"api-key": api_key}
                url = f"https://mainnet.helius-rpc.com/v1/parsed-events/transaction-history?{urlencode(params)}"
                body = {
                    "address": address,
                    "limit": 100,
                    "sortOrder": "desc",
                    "commitment": "confirmed",
                    "tokenAccounts": "balanceChanged",
                    "time": {"gte": cutoff},
                }
                if pagination_token:
                    body["paginationToken"] = pagination_token
                request = Request(url, data=json.dumps(body).encode(), method="POST", headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "Exitability/1.0",
                })
                with urlopen(request, timeout=45) as response:
                    page = json.loads(response.read())
                if not isinstance(page, dict) or not isinstance(page.get("data"), list):
                    return self._json(502, {"error": "Helius returned an unreadable history page."})
                batch = page["data"]
                transactions.extend(batch)
                if len(batch) < 100:
                    break
                pagination_token = page.get("paginationToken")
                if not pagination_token:
                    break
            else:
                truncated = bool(pagination_token)

            rows = []
            protocol_counts = {}
            incoming = []
            for tx in transactions:
                if not isinstance(tx, dict):
                    continue
                parsed = tx.get("parsed") if isinstance(tx.get("parsed"), dict) else {}
                summary = parsed.get("summary") if isinstance(parsed.get("summary"), dict) else {}
                parsed_data = summary.get("parsedData") if isinstance(summary.get("parsedData"), dict) else {}
                source = str(parsed_data.get("protocol") or "")
                kind = str(summary.get("type") or "")
                description = str(summary.get("description") or "")
                searchable = " ".join((source, kind, description)).lower()
                protocols = [name for name in ("Jupiter", "Jito", "Marinade", "Kamino", "Tensor", "Drift", "Orca", "Raydium", "Sanctum", "Pyth", "Wormhole", "Magic Eden") if name.lower() in searchable]
                for name in protocols:
                    protocol_counts[name] = protocol_counts.get(name, 0) + 1
                for transfer in parsed.get("tokenTransfers", []) or []:
                    if not isinstance(transfer, dict):
                        continue
                    recipient = transfer.get("toUserAccount") or transfer.get("to")
                    if recipient == address:
                        incoming.append({
                            "symbol": transfer.get("tokenSymbol") or transfer.get("symbol") or "Unknown token",
                            "mint": transfer.get("mint") or "",
                            "amount": transfer.get("tokenAmount") or transfer.get("rawTokenAmount") or transfer.get("amount"),
                            "signature": tx.get("signature", ""),
                            "timestamp": parsed.get("blockTime"),
                        })
                rows.append({
                    "signature": tx.get("signature", ""),
                    "timestamp": parsed.get("blockTime"),
                    "type": kind or "TRANSACTION",
                    "source": source or "Unknown program",
                    "description": description,
                    "protocols": protocols,
                })
            return self._json(200, {
                "transactions": rows,
                "incomingTokenTransfers": incoming[:100],
                "protocolCounts": protocol_counts,
                "scanned": len(rows),
                "years": years,
                "truncated": truncated,
                "asOf": int(time.time()),
                "provider": "Helius",
            })
        except HTTPError as exc:
            if exc.code in (401, 403):
                detail = "Helius denied historical transaction access. Check that the Helius API key is valid and that the project can access Parsed Events."
            elif exc.code == 429:
                detail = "Helius rate-limited the history scan. Wait briefly and try again."
            else:
                detail = f"Helius history request returned HTTP {exc.code}."
            return self._json(exc.code if 400 <= exc.code < 500 else 502, {"error": detail})
        except (URLError, TimeoutError):
            return self._json(502, {"error": "Could not reach Helius history service. Try again shortly."})
        except (ValueError, TypeError, KeyError) as exc:
            return self._json(502, {"error": "Helius returned an unreadable history response."})

    def jupiter_quotes(self):
        global LAST_JUPITER_CALL
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 12000:
                return self._json(400, {"error": "Invalid request size."})
            payload = json.loads(self.rfile.read(length))
            input_mint = payload.get("inputMint")
            output_mint = payload.get("outputMint")
            quotes = payload.get("quotes", [])
            if not isinstance(input_mint, str) or not BASE58.fullmatch(input_mint):
                return self._json(400, {"error": "Invalid input token mint."})
            if not isinstance(output_mint, str) or not BASE58.fullmatch(output_mint):
                return self._json(400, {"error": "Invalid output token mint."})
            if input_mint == output_mint:
                return self._json(400, {"error": "Input and output token are the same; no quote is needed."})
            if not isinstance(quotes, list) or not quotes or len(quotes) > 3:
                return self._json(400, {"error": "Provide between one and three quote amounts."})
            if any(not isinstance(q, dict) or not AMOUNT.fullmatch(str(q.get("amount", ""))) or int(q["amount"]) <= 0 for q in quotes):
                return self._json(400, {"error": "Quote amounts must be positive integer token units."})
            key = os.environ.get("JUPITER_API_KEY", "").strip()
            results = []
            for quote_item in quotes:
                params = urlencode({"inputMint": input_mint, "outputMint": output_mint, "amount": str(quote_item["amount"])})
                request = Request(f"https://api.jup.ag/swap/v2/order?{params}", headers={"Accept": "application/json"})
                if key:
                    request.add_header("x-api-key", key)
                try:
                    with JUPITER_LOCK:
                        if not key:
                            wait = 2.05 - (time.monotonic() - LAST_JUPITER_CALL)
                            if wait > 0:
                                time.sleep(wait)
                        LAST_JUPITER_CALL = time.monotonic()
                        with urlopen(request, timeout=25) as response:
                            data = json.loads(response.read())
                    results.append({
                        "share": quote_item.get("share"),
                        "inAmount": data.get("inAmount"),
                        "outAmount": data.get("outAmount"),
                        "router": data.get("router"),
                        "feeBps": data.get("feeBps"),
                        "feeMint": data.get("feeMint"),
                        "error": data.get("errorMessage") or data.get("error"),
                    })
                except HTTPError as exc:
                    if exc.code == 400:
                        detail = "No Jupiter route is available for this token and amount."
                    else:
                        try:
                            detail = json.loads(exc.read()).get("error", "Jupiter quote failed.")
                        except Exception:
                            detail = "Jupiter quote failed. Check rate limits and API access."
                        detail = f"Jupiter HTTP {exc.code}: {detail}"
                    results.append({"share": quote_item.get("share"), "error": detail})
                except (URLError, TimeoutError):
                    results.append({"share": quote_item.get("share"), "error": "Could not reach Jupiter. Try again shortly."})
            return self._json(200, {"quotes": results})
        except (ValueError, TypeError, KeyError):
            return self._json(400, {"error": "Invalid quote request."})


class RequestAdapter(Handler):
    """Expose Flask's request in the small interface used by the API handlers."""

    def __init__(self):
        self.path = request.path
        self.headers = request.headers
        self.rfile = io.BytesIO(request.get_data())


@app.get("/")
def home():
    return send_from_directory(PUBLIC_ROOT, "welcome.html")


@app.get("/<path:filename>")
def pages(filename):
    if filename not in {"welcome.html", "index.html", "airdrops.html"}:
        return Response("Not found", status=404, content_type="text/plain; charset=utf-8")
    return send_from_directory(PUBLIC_ROOT, filename)


@app.post("/api/<path:endpoint>")
def api(endpoint):
    adapter = RequestAdapter()
    adapter.path = "/api/" + endpoint
    return Handler.do_POST(adapter)


@app.errorhandler(413)
def request_too_large(_error):
    return Response(
        json.dumps({"error": "Request body is too large."}),
        status=413,
        content_type="application/json; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8769"))
    print(f"Exitability listening on 0.0.0.0:{port}")
    app.run(host="0.0.0.0", port=port, threaded=True)
