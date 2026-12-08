import xmlrpc.client

proxy = xmlrpc.client.ServerProxy(
    "http://localhost:1080",
    allow_none=True
)

scope_path = "双向DCDC/Scope2"
csv_path = r"D:\PLECS4.7.5\projects\Scope2.csv"

try:
    print("正在导出 Scope2 波形...")

    result = proxy.plecs.scope(
        scope_path,
        "ExportCSV",
        csv_path
    )

    print("导出成功！")
    print("文件位置：", csv_path)
    print("返回结果：", result)

except Exception as e:
    print("导出失败：", e)