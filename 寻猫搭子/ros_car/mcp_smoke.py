"""List the stdio tools offline. Only --status, --request or --stop contact the gateway."""

import argparse
import asyncio
import json
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--status", action="store_true")
    action.add_argument("--request", type=json.loads, metavar="JSON")
    action.add_argument("--stop", action="store_true")
    args = parser.parse_args()
    command = Path(__file__).resolve().with_name("mcp-server.command")
    async with stdio_client(StdioServerParameters(command=str(command))) as streams:
        async with ClientSession(*streams) as client:
            info = await client.initialize()
            names = sorted(tool.name for tool in (await client.list_tools()).tools)
            print(info.serverInfo.name, names)
            assert names == ["songguo_request", "songguo_status", "songguo_stop"]
            assert not (await client.list_resources()).resources
            assert not (await client.list_resource_templates()).resourceTemplates
            assert not (await client.list_prompts()).prompts
            if args.status or args.stop or args.request is not None:
                name = "songguo_status" if args.status else "songguo_stop" if args.stop else "songguo_request"
                result = await client.call_tool(name, args.request or {})
                print(result.content[0].text)
                return int(result.isError)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
