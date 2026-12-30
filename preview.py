"""Simulated readings only. No account or login routes."""
import asyncio
from aiohttp import web
import monitor as m

async def demo(app):
    task=asyncio.create_task(m.monitor(states["Demo"],"Demo",None))
    yield
    task.cancel()
    await asyncio.gather(task,return_exceptions=True)
    states["Demo"]["db"].close()

if __name__=="__main__":
    states={"Demo":{"status":"Starting demo"}}
    app=m.dashboard(states)
    app.cleanup_ctx.append(demo)
    web.run_app(app,host="0.0.0.0",port=3000,access_log=None)
