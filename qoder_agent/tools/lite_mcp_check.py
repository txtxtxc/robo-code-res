#!/usr/bin/env python3
"""只读自检（等价于 examples/hackathon_probe.py 的检查项，且能容忍服务端返回的形状）
用法： python3 ~/lite_mcp_check.py [--url http://127.0.0.1:8765/mcp] [--token XXX]
不发送任何运动指令。
"""
import argparse
import asyncio
import json
import pathlib
import sys


def load_token_from(path_variants):
    for p in path_variants:
        f = pathlib.Path(p)
        if f.is_file():
            return f.read_text(encoding="utf-8").strip()
    return ""


async def main(args) -> int:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    import httpx2

    token = args.token or load_token_from([
        "/home/txc/lite-community/.work/mcp_token",
        pathlib.Path.home() / ".mcp_token",
    ])
    if not token:
        print("✗ 没有 token：用 --token 或把 token 放到 ~/.mcp_token", file=sys.stderr)
        return 2

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx2.AsyncClient(headers=headers, timeout=30.0) as client:
        async with streamable_http_client(args.url, http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                print(f"→ 已连接 {args.url}")

                tools = [t.name for t in (await session.list_tools()).tools]
                print(f"→ 工具 {len(tools)} 个：{', '.join(tools)}\n")

                async def call(name, **kw):
                    res = await session.call_tool(name, kw)
                    txt = res.content[0].text if res.content else "{}"
                    return json.loads(txt)

                fails = 0

                # 1) capabilities
                caps = await call("capabilities")
                print("=== capabilities")
                print(f"  速率 {caps.get('rate_hz')} Hz   模式 {caps.get('available_modes')}   frame {caps.get('pose_frame')}")
                print(f"  armed={caps.get('armed')}")

                # 相机：服务端可能混入 service_available(bool) / detail(str)，要跳过非字典值
                cams = caps.get("cameras") or {}
                if isinstance(cams, dict):
                    cam_rows = {k: v.get("available") for k, v in cams.items() if isinstance(v, dict)}
                    if cam_rows:
                        print(f"  相机 {cam_rows}")
                    else:
                        print(f"  相机：无可用（service_available={cams.get('service_available')}，{cams.get('detail','')[:60]}）")
                else:
                    print(f"  相机：{cams}")

                # 2) get_status
                st = (await call("get_status")).get("status", {})
                print("\n=== get_status")
                print(f"  armed={st.get('armed')} stopped={st.get('stopped')} mode={st.get('mode')}")
                down = st.get("downstream") or {}
                print(f"  下游 {down.get('state') if down.get('available') else '未收到 MoveStatus'}")

                # 3) get_joint_state
                js = await call("get_joint_state")
                age = js.get("age_s")
                print(f"\n=== get_joint_state（age_s={age}）")
                if age is not None and age > 0.2:
                    print("  ✗ 反馈陈旧（>0.2s）")
                    fails += 1
                joints = js.get("joints") or {}
                nz = {k: round((v or {}).get("position", 0.0), 4) for k, v in joints.items()
                      if abs((v or {}).get("position", 0.0)) > 1e-6}
                print(f"  关节 {len(joints)} 个，非零 {len(nz)} 个：{nz if nz else '全部在零位'}")

                # 4) get_ee_state
                ee = await call("get_ee_state")
                arms = ee.get("arms") or {}
                print("\n=== get_ee_state")
                for side, v in arms.items():
                    p = (v or {}).get("position")
                    if p:
                        print(f"  {side}: [{p[0]:.3f}, {p[1]:.3f}, {p[2]:.3f}]")

                # 5) get_gripper_state
                gs = await call("get_gripper_state")
                print(f"\n=== get_gripper_state（travel {gs.get('travel_m')} m）")
                for side, v in (gs.get("grippers") or {}).items():
                    print(f"  {side}: {v.get('opening_m')} m")

                print("\n" + ("✓ 只读自检通过：网络 / token / 客户端 / 状态反馈都正常"
                              if fails == 0 else f"✗ {fails} 项异常"))
                return 0 if fails == 0 else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8765/mcp")
    ap.add_argument("--token", default="")
    a = ap.parse_args()
    try:
        raise SystemExit(asyncio.run(main(a)))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except Exception as exc:
        print(f"\n✗ 连接或调用失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        print("  检查：MCP 服务是否在跑、端口/token 对不对", file=sys.stderr)
        raise SystemExit(1)
