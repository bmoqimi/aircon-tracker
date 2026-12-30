PAGE="""<!doctype html><html lang=en><meta charset=utf-8><title>Aircon Tracker | SERVICE</title>
<meta name=viewport content="width=device-width, initial-scale=1">
<style>
body{background:#edf4f3;color:#193642;font:16px system-ui;margin:0}
main{max-width:380px;margin:9vh auto;padding:36px;background:white;border-radius:20px;box-shadow:0 12px 40px #173a4214}
small{font-weight:bold;letter-spacing:2px;color:#007565}
h1{font-size:27px;margin:10px 0 24px}
input,button{box-sizing:border-box;width:100%;padding:12px;border:1px solid #9eb4b6;border-radius:8px;font:inherit;margin:7px 0 16px}
button{color:white;background:#00695c;border:none;cursor:pointer;font-weight:bold}
p,output{font-size:14px;color:#42606a}output{display:block;margin:-7px 0 16px}
</style><link rel="stylesheet" href="/portal.css"><body class="portal-form"><nav class="portal" aria-label="Portal"><a href="/">Overview</a><a href="/xiaomi/">Xiaomi</a><a href="/smartlife/">Smart Life</a><a href="/#health">Health</a></nav><main><small>AIRCON TRACKER</small><h1>SERVICE</h1>
<p>MESSAGE</p><form method=post action="/login/SOURCE" autocomplete=off>
<label>Email<input type=email name=email required autofocus></label>
<label>Password<input id=p type=password name=password required autocomplete=off></label>
<output id=hint>Paste your password with Ctrl+V.</output>
<label style="display:block"><input type=checkbox name=save style="width:auto"> Save in Windows Credential Manager for automatic reconnect</label><button>Sign in</button></form>
<p>This local tracker uses your credentials to connect to Mitsubishi. Saving is optional. Leave unchecked for memory only.</p></main>
<script src="/input.js"></script></html>"""
