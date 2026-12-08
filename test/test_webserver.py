import xmlrpc.client

proxy = xmlrpc.client.ServerProxy(
    "http://localhost:1080",
    allow_none=True
)

for method in ["plecs.webserver", "plecs.scope"]:
    print("\n接口：", method)
    try:
        print(proxy.system.methodHelp(method))
    except Exception as e:
        print("查询失败：", e)