"""Optional official Python MCP SDK integration; pip install mcp first."""
import argparse,asyncio,httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
async def main(url):
    async with httpx.AsyncClient() as c:
        token=(await c.post(url+'/api/eval/token',json={'city':'Bengaluru','diet':'veg','budget':500})).raise_for_status().json()['token']
    async with streamablehttp_client(url+'/mcp',headers={'Authorization':'Bearer '+token}) as (read,write,_):
        async with ClientSession(read,write) as session:
            print(await session.initialize());tools=await session.list_tools();assert len(tools.tools)==8
            result=await session.call_tool('search_restaurants',{'max_price':300});assert not result.isError;print('Official SDK MCP test passed')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--url',default='http://127.0.0.1:8000');asyncio.run(main(p.parse_args().url.rstrip('/')))
