"""Small local proxy that keeps the CoinGecko API key out of the browser."""
import json
import os
import re
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
BASE58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
AMOUNT = re.compile(r"^[0-9]{1,40}$")
JUPITER_LOCK = threading.Lock()
LAST_JUPITER_CALL = 0.0
SOLANA_RPC_METHODS = {"getBalance", "getTokenAccountsByOwner"}
DEFAULT_SOLANA_RPC_URL = "https://api.mainnet.solana.com"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def _json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/api/solana/rpc":
            return self.solana_rpc()
        if self.path == "/api/jupiter/quotes":
            return self.jupiter_quotes()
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


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8769"))
    print(f"Exitability listening on 0.0.0.0:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
