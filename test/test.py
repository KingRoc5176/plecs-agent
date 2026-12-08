
import xmlrpc.client

# 连接本机 PLECS RPC 服务
proxy = xmlrpc.client.ServerProxy(
    "http://localhost:1080",
    allow_none=True
)

try:
    # 获取 PLECS 支持的 RPC 方法
    methods = proxy.system.listMethods()

    print("=" * 40)
    print("PLECS RPC 连接成功！")
    print("=" * 40)

    print("\n可用接口：")

    for method in methods:
        print(method)

except Exception as e:
    print("连接失败：", e)
