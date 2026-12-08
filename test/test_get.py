import xmlrpc.client

proxy = xmlrpc.client.ServerProxy(
    "http://localhost:1080",
    allow_none=True
)

component_path = "双向DCDC/R1"

try:
    print("修改前：")
    print(proxy.plecs.get(component_path))

    proxy.plecs.set(component_path, "R", "0.3")

    print("\n修改后：")
    print(proxy.plecs.get(component_path))

except Exception as e:
    print("操作失败：", e)