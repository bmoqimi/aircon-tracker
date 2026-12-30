"""Read-only LAN view for an existing local tracker. No account or control routes."""
import ipaddress
import sys
from aiohttp import web, ClientSession, ClientTimeout

PORT = 18793
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")))


def create(address):
    ip = ipaddress.IPv4Address(address)
    if not any(ip in net for net in PRIVATE):
        raise ValueError("A private LAN address is required")
    subnet = ipaddress.ip_network(f"{ip}/24", strict=False)

    async def read(req):
        if (req.host != f"{ip}:{PORT}" or req.method != "GET"
                or ipaddress.ip_address(req.remote) not in subnet):
            raise web.HTTPForbidden()
        params = {k:v for k,v in req.query.items() if k in {"service","from","to","analysis"}}
        headers = {"Cache-Control":"no-store", "X-Frame-Options":"DENY",
                   "Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'"}
        async with ClientSession(timeout=ClientTimeout(total=15)) as session:
            async with session.get(f"http://127.0.0.1:{PORT}"+req.path,
                                   params=params,allow_redirects=False) as response:
                if response.status!=200:
                    raise web.HTTPBadGateway()
                if req.path=="/data":
                    data=public_data(await response.json())
                    return web.json_response(data,headers=headers)
                if req.path=="/history.csv":
                    headers["Content-Disposition"]="attachment; filename=ecodan.csv"
                return web.Response(body=await response.read(),headers=headers,
                    content_type="text/html" if req.path=="/" else "text/csv",charset="utf-8")

    app=web.Application()
    for path in ("/","/data","/history.csv"):
        app.router.add_get(path,read,allow_head=False)
    return app


def public_data(data):
    return {k:v for k,v in data.items() if k in {
        "source","services","rows","points","marks","status","reports","active",
        "start","end","analysis","placement","placement_time"}} | {"local":False}


if __name__=="__main__":
    web.run_app(create(sys.argv[1]),host=sys.argv[1],port=PORT,access_log=None,print=None)
