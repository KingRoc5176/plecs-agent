import ast, pathlib
for p in [pathlib.Path("agent/tuning/engine.py"), pathlib.Path("agent/tuning/bridge.py"), pathlib.Path("agent/tuning/advisor.py"), pathlib.Path("agent/tuning/metrics.py"), pathlib.Path("agent/tuning/records.py"), pathlib.Path("agent/tuning/params.py"), pathlib.Path("agent/auto_tuner.py")]:
    tree = ast.parse(p.read_text(encoding="utf-8"))
    print("==", p)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            has_ret = any(isinstance(n, ast.Return) and n.value is not None for n in ast.walk(node))
            last = node.body[-1]
            print("   %-28s ret=%s last=%s" % (node.name, has_ret, type(last).__name__))
