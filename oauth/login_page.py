"""The one HTML page the remote server shows: a passphrase form."""

from __future__ import annotations

from html import escape

CSP = ("default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https://claude.ai https://claude.com; "
       "frame-ancestors 'none'; base-uri 'none'")


def render(req_id: str, client_name: str | None, error: str | None = None, disabled: bool = False) -> str:
    who = escape(client_name or "Claude")
    err = f'<p class="err" role="alert">{escape(error)}</p>' if error else ""
    form = "" if disabled else f"""
      <form method="post" action="/login">
        <input type="hidden" name="req" value="{escape(req_id)}">
        <label for="p">Passphrase</label>
        <input id="p" name="passphrase" type="password" autocomplete="current-password" autofocus required>
        <button type="submit">Allow access</button>
      </form>"""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Training data sign-in</title>
<style>
  :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
  body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: Canvas; }}
  main {{ width: min(360px, 90vw); padding: 28px; border: 1px solid #8884; border-radius: 12px; }}
  h1 {{ font-size: 1.2rem; margin: 0 0 6px; }}
  p {{ margin: 0 0 18px; opacity: .8; line-height: 1.4; }}
  label {{ display: block; font-size: .9rem; margin-bottom: 6px; }}
  input[type=password] {{ width: 100%; box-sizing: border-box; padding: 10px; font-size: 1rem;
    border-radius: 8px; border: 1px solid #8888; }}
  button {{ margin-top: 14px; width: 100%; padding: 10px; font-size: 1rem; border: 0; border-radius: 8px;
    background: #2f6fde; color: white; cursor: pointer; }}
  .err {{ color: #d33; opacity: 1; }}
</style></head>
<body><main>
  <h1>Training data</h1>
  <p><strong>{who}</strong> wants read access to your workouts, sleep and recovery data.</p>
  {err}{form}
</main></body></html>"""
