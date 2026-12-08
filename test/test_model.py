
import xmlrpc.client

proxy = xmlrpc.client.ServerProxy(
    "http://localhost:1080",
    allow_none=True
)

methods = [
    "plecs.get",
    "plecs.statistics",
    "plecs.load",
    "plecs.simulate"
]

for method in methods:
    print("\n" + "=" * 50)
    print("接口：", method)
    print("=" * 50)

    try:
        result = proxy.system.methodHelp(method)
        print(result)
    except Exception as e:
        print("查询失败：", e)
