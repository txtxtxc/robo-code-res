"""mcp SDK v1（FastMCP）与 v2（MCPServer）的兼容层：直接复用 physbrain_mcp 的实现。

两个服务都是 lite_mcp_server 里的兄弟包，同一份安装、同一代 SDK，
没必要复制一份兼容代码；这里只做转发，保证视服务自己的命名空间完整。
"""

from physbrain_mcp.mcp_compat import (  # noqa: F401
    build_app,
    image_content,
    image_data_uri,
    sdk_major,
)
