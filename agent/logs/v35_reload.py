"""V3.5：强制重载实验模型（close -> load），并逐步 RPC 回读取证。

流程：
    1. 记录 close 前内存状态（模型根参数 + 两个 PI 参数）；
    2. plecs.close(model) 关闭内存模型，使磁盘文件成为唯一来源；
    3. plecs.load(file) 从磁盘重新加载；
    4. 回读模型根参数 + 两个 PI 参数（即“磁盘加载后的初始值”）；
    5. 检查是否产生同名副本实例。

安全：不接受任何参数写入，不调用 plecs.save，不写模型文件。
"""
import socket
import xmlrpc.client

socket.setdefaulttimeout(120)

URL = "http://localhost:1080"
MODEL = "双向DCDC_agent_v3_test"
CTRL_I = MODEL + "/Continuous PID\nController"
CTRL_V = MODEL + "/Continuous PID\nController1"
FILE = "D:/PLECS/projects/双向DCDC_agent_v3_test.plecs"

KEYS_MODEL = ("Name", "TimeSpan", "MaxStep", "Solver", "StartTime")
KEYS_PI = ("kp", "ki", "kd", "kf", "up_limit", "low_limit", "aw_method",
           "kbc", "ex_sat", "sat_lim")


def px():
    return xmlrpc.client.ServerProxy(URL, allow_none=True)


def fetch(path, keys):
    """返回 {key: value}，失败返回 None。"""
    try:
        res = px().plecs.get(path)
    except xmlrpc.client.Fault as exc:
        print("    [Fault] %s" % exc.faultString)
        return None
    except Exception as exc:  # noqa: BLE001
        print("    [Err] %r" % (exc,))
        return None

    data = {}

    for item in res:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            data[item[0]] = item[1]

    return {k: data.get(k) for k in keys} if keys else data


def show(title, path, keys):
    print("  %s" % title)
    got = fetch(path, keys)

    if got is None:
        return None

    for k in keys:
        print("    %-10s = %s" % (k, got.get(k)))

    return got


def main():
    print("=" * 72)
    print("[1] close 前内存状态")
    show("模型根：", MODEL, KEYS_MODEL)
    show("电流环：", CTRL_I, ("kp", "ki", "kd"))
    show("电压环：", CTRL_V, ("kp", "ki", "kd"))

    print("=" * 72)
    print("[2] plecs.close(%r)" % MODEL)

    try:
        print("  返回：%r" % (px().plecs.close(MODEL),))
    except xmlrpc.client.Fault as exc:
        print("  Fault：%s" % exc.faultString)
        print("  -> close 失败，停止（不继续 load，避免状态不明）")
        return 1
    except Exception as exc:  # noqa: BLE001
        print("  Err：%r" % (exc,))
        print("  -> close 异常，停止")
        return 1

    print("[3] 关闭后探测（预期全部 Fault：模型已不在内存）")
    fetch(MODEL, KEYS_MODEL)

    print("=" * 72)
    print("[4] plecs.load(%r)" % FILE)

    try:
        print("  返回：%r" % (px().plecs.load(FILE),))
    except xmlrpc.client.Fault as exc:
        print("  Fault：%s" % exc.faultString)
        print("  -> 加载失败，停止并保留现场")
        return 1
    except Exception as exc:  # noqa: BLE001
        print("  Err：%r" % (exc,))
        return 1

    print("=" * 72)
    print("[5] 加载后内存状态（磁盘初始值，未经任何写入）")
    show("模型根：", MODEL, KEYS_MODEL)
    pi_i = show("电流环：", CTRL_I, ("kp", "ki", "kd"))
    pi_v = show("电压环：", CTRL_V, ("kp", "ki", "kd"))

    print("=" * 72)
    print("[6] 同名副本检查")
    for name in (MODEL + "1", MODEL + "_1"):
        fetch(name, None)

    print("=" * 72)
    print("判定：")
    print("  磁盘电流环 kp/ki = 0.046053 / 41.8663")
    print("  当前内存电流环   = %s / %s" % (
        (pi_i or {}).get("kp"), (pi_i or {}).get("ki")))
    print("  磁盘电压环 kp/ki = 0.36895 / 62.79999")
    print("  当前内存电压环   = %s / %s" % (
        (pi_v or {}).get("kp"), (pi_v or {}).get("ki")))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
