"""V3.2：通过 PLECS XML-RPC 加载实验副本并回读结构（不使用 save/set）。"""
import socket
import xmlrpc.client

socket.setdefaulttimeout(120)
p = xmlrpc.client.ServerProxy("http://localhost:1080", allow_none=True)

PATH = r"D:\PLECS\projects\双向DCDC_agent_v3_test.plecs"
MODEL = "双向DCDC_agent_v3_test"

print("=== methodHelp(plecs.load) ===")
try:
    print(p.system.methodHelp("plecs.load"))
except Exception as e:
    print("help 失败:", type(e).__name__, e)

print("=== plecs.load ===")
try:
    r = p.plecs.load(PATH)
    print("load 返回:", repr(r))
except Exception as e:
    print("load 失败:", type(e).__name__, e)
    raise SystemExit(1)

print("=== 回读元件 ===")
for comp in ("Out1", "Out2", "Vm2", "Am1",
             "Continuous PID\nController", "Continuous PID\nController1"):
    try:
        print("%-28s -> %s" % (comp.replace("\n", "<LF>"),
                               p.plecs.get("%s/%s" % (MODEL, comp))))
    except Exception as e:
        print("%-28s -> 失败 %s: %s" % (comp.replace("\n", "<LF>"), type(e).__name__, e))
