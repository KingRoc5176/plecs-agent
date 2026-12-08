"""V3.5：重载行为探测（只做 load/get/close 探测，绝不 save）。

目的：确认 plecs.load 是否真的把磁盘文件读进内存，
以及内存中是否存在同名/多个模型实例。

探测项：
    1. load(正斜杠路径) 前后 电流环 kp（磁盘 0.046053 vs 内存 0.0552636）；
    2. 模型根路径的参数（若可读，可看 TimeSpan / MaxStep）；
    3. 名称冲突可能产生的副本（...1 / ..._1 等）。
"""
import socket
import xmlrpc.client

socket.setdefaulttimeout(120)

URL = "http://localhost:1080"
MODEL = "双向DCDC_agent_v3_test"
CTRL_I = MODEL + "/Continuous PID\nController"
CTRL_V = MODEL + "/Continuous PID\nController1"
FILE = "D:/PLECS/projects/双向DCDC_agent_v3_test.plecs"


def px():
    return xmlrpc.client.ServerProxy(URL, allow_none=True)


def kp(path, key):
    try:
        res = px().plecs.get(path)
    except xmlrpc.client.Fault as exc:
        return "Fault: %s" % exc.faultString
    except Exception as exc:  # noqa: BLE001
        return "Err: %r" % (exc,)

    for item in res:
        if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] == key:
            return item[1]

    return None


def main():
    p = px()

    print("== 探测 1：load 前内存值 ==")
    print("  电流环 kp =", kp(CTRL_I, "kp"), " ki =", kp(CTRL_I, "ki"))
    print("  电压环 kp =", kp(CTRL_V, "kp"), " ki =", kp(CTRL_V, "ki"))

    print("== 探测 2：plecs.load(正斜杠绝对路径) ==")

    try:
        print("  返回：%r" % (p.plecs.load(FILE),))
    except xmlrpc.client.Fault as exc:
        print("  Fault：%s" % exc.faultString)
    except Exception as exc:  # noqa: BLE001
        print("  Err：%r" % (exc,))

    print("== 探测 3：load 后内存值 ==")
    print("  电流环 kp =", kp(CTRL_I, "kp"), " ki =", kp(CTRL_I, "ki"))

    print("== 探测 4：模型根路径参数 ==")

    for path in (MODEL, MODEL + "1", MODEL + "_1"):
        try:
            res = px().plecs.get(path)
            print("  %s -> %d 项" % (path, len(res)))
            for item in res[:8]:
                print("     ", item)
        except xmlrpc.client.Fault as exc:
            print("  %s -> Fault: %s" % (path, exc.faultString))

    print("== 探测 5：同路径副本元件的存在性 ==")

    for path in (MODEL + "1/Continuous PID\nController",
                 MODEL + "_1/Continuous PID\nController"):
        print("  %s -> kp = %s" % (path, kp(path, "kp")))


if __name__ == "__main__":
    main()
