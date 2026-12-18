"""pytest 收集规则：只让真正写成 pytest 用例的文件进来。

为什么需要这个文件（实测，2026-11-12）
--------------------------------------
`test/` 下的历史文件分两类：

    * **pytest 风格**：带 `test_*` 函数 —— `v40_tuning_logic_test.py`、
      `v41_optimizer_test.py`、`v77_roundtrip_geometry_test.py`；
    * **脚本风格**：整篇自上而下执行、没有 `test_*` 函数 —— `v70`~`v76`、
      以及更早的 `test_get.py` / `test_simulate.py` 等。

第二类文件名同样匹配 pytest 默认的 `test_*.py` / `*_test.py`，所以
`pytest test` 会把它们**当模块 import**；而 import 就等于把整篇跑一遍：

    - `test_simulate.py` 第 1 行起就 `import xmlrpc.client` 并立刻仿真；
    - `v72_tune_pi_test.py` 会真的做 PI 整定、替换 PLECS 当前打开的模型；
    - `v75_circuit_ops_test.py` 会跑 55 项并写临时目录。

`--collect-only` 也挡不住（收集阶段就是 import）。因此这里显式忽略它们：
这些脚本请照旧用 `python test\\vXX_xxx_test.py` 单独运行。

`collect_ignore` 只影响「目录递归收集」，不影响命令行**显式点名**的文件，
所以 `pytest test\\v77_roundtrip_geometry_test.py -q` 依然照常工作。
"""

collect_ignore = [
    # 早年的一次性 RPC 探针（模块级直接跑仿真）
    "test_get.py",
    "test_load.py",
    "test_model.py",
    "test_scope.py",
    "test_simulate.py",
    "test_simulate_help.py",
    "test_webserver.py",
    # V7.0~V7.6 的脚本式验证（`check()` + 分节打印，无 `test_*` 函数）
    "v70_readonly_tools_test.py",
    "v71_build_open_test.py",
    "v72_tune_pi_test.py",
    "v73_channel_semantics_test.py",
    "v74_model_ops_test.py",
    "v75_circuit_ops_test.py",
    "v76_transient_save_test.py",
    # V8.1 搬家回归：L5 会真的载入模型 + 仿真（默认自动跳过，但 pytest
    # 收集阶段是 import，等于把整篇跑一遍，所以必须排除）
    "v81_migration_test.py",
    # V8.2 / V8.3 也是脚本式（模块级读本机 ~/.codex/config.toml / 读样例模型，
    # 缺文件直接 sys.exit），pytest 收集阶段 import 会中断整个会话，必须排除
    "v82_codex_mcp_test.py",
    "v83_power_layout_test.py",
]
