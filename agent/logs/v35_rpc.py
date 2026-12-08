"""V3.5 阶段：PLECS XML-RPC 直连助手（只做 load / get，绝不 save）。

用法：
    python agent/logs/v35_rpc.py get  <元件路径> [更多路径...]
    python agent/logs/v35_rpc.py load <模型文件绝对路径>
    python agent/logs/v35_rpc.py tryget <元件路径> [更多路径...]

说明：
    - get   : 打印该元件的全部参数（与 MCP get_component 同一 RPC 方法）；
    - load  : 调用 plecs.load(file) 把磁盘模型加载进 PLECS 内存；
    - tryget: 与 get 相同，但单个路径失败不影响其他路径（用于探测）。
    本脚本不调用 plecs.save，不写任何模型文件。
"""
import sys
import xmlrpc.client

URL = "http://localhost:1080"


def proxy():
    return xmlrpc.client.ServerProxy(URL, allow_none=True)


def do_get(paths, tolerant=False):
    p = proxy()
    rc = 0

    for path in paths:
        print("=" * 70)
        print("组件路径：%s" % path)

        try:
            res = p.plecs.get(path)
        except xmlrpc.client.Fault as exc:
            print("  RPC Fault：%s" % exc.faultString)
            rc = 1
            if not tolerant:
                return rc
            continue

        for item in res:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                print("  %-22s = %s" % (item[0], item[1]))
            else:
                print("  %s" % (item,))

    return rc


def do_load(filename):
    p = proxy()
    print("plecs.load(%r) ..." % filename)

    try:
        res = p.plecs.load(filename)
    except xmlrpc.client.Fault as exc:
        print("加载失败：RPC Fault -32500 -> %s" % exc.faultString)
        return 1

    print("加载返回：%r" % (res,))

    return 0


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2

    cmd = sys.argv[1]

    if cmd == "get":
        return do_get(sys.argv[2:])
    if cmd == "tryget":
        return do_get(sys.argv[2:], tolerant=True)
    if cmd == "load":
        return do_load(sys.argv[2])

    print("未知子命令：%s" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main())
