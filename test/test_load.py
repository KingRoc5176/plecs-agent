import xmlrpc.client

proxy = xmlrpc.client.ServerProxy(
    "http://localhost:1080",
    allow_none=True
)

model_path = r"D:\PLECS4.7.5\projects\双向DCDC.plecs"

try:
    result = proxy.plecs.load(model_path)
    print("模型加载成功！")
    print("返回结果：", result)
except Exception as e:
    print("模型加载失败：", e)