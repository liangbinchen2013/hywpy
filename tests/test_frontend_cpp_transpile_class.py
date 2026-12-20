"""Regression tests for dialect ``class`` and ``struct`` support."""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout

import pytest

from hywpy.errors import HywpyError
from hywpy.frontend import parse, transpile_cpp_host
from hywpy.frontend.interpolation import interpolate_module


def _transpile(source: str, *, filename: str = "class_test.hywpy"):
    module = parse(source, host="cpp", filename=filename)
    interpolated = interpolate_module(module)
    return transpile_cpp_host(module, block_codes=interpolated)


def _execute(generated, *, stdin: str = "", argv: tuple[str, ...] = ()) -> str:
    stdout = io.StringIO()
    old_argv = sys.argv
    old_stdin = sys.stdin
    sys.argv = ["main.py", *argv]
    sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(stdout):
            exec(compile(generated.source, "<generated>", "exec"), {"__name__": "__main__"})
    finally:
        sys.argv = old_argv
        sys.stdin = old_stdin
    return stdout.getvalue()


def test_class_with_python_style_init_and_method() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "class Edge {\n"
        "    def __init__(self, to, cap, rev) {\n"
        "        self.to = to\n"
        "        self.cap = cap\n"
        "        self.rev = rev\n"
        "    }\n"
        "    def describe(self) {\n"
        '        return "edge"\n'
        "    }\n"
        "}\n"
        "int main() {\n"
        "    Edge e(1, 2, 3)\n"
        "    Edge f = Edge(4, 5, 6)\n"
        "    std::cout << e.to << e.cap << e.rev << std::endl\n"
        '    std::cout << f.to << f.cap << f.rev << " " << e.describe() << std::endl\n'
        "}\n"
    )

    assert "class Edge:" in generated.source
    assert "def __init__(self, to, cap, rev):" in generated.source
    assert "def describe(self):" in generated.source
    assert _execute(generated) == "123\n456 edge\n"


def test_struct_fields_without_semicolons_and_default_constructor() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "struct Edge {\n"
        "    int to\n"
        "    int cap\n"
        "    int rev\n"
        "}\n"
        "def new_edge(t, c, r) {\n"
        "    e = Edge()\n"
        "    e.to = t\n"
        "    e.cap = c\n"
        "    e.rev = r\n"
        "    return e\n"
        "}\n"
        "int main() {\n"
        "    a = new_edge(1, 2, 3)\n"
        "    b = Edge(4, 5, 6)\n"
        "    c = Edge()\n"
        '    std::cout << a.to << a.cap << a.rev << " " << b.to << b.cap << b.rev\n'
        '              << " " << c.to << c.cap << c.rev << std::endl\n'
        "}\n"
    )

    assert "self.to = (0 if to is None else to)" in generated.source
    assert "e = Edge (  )" in generated.source
    assert _execute(generated) == "123 456 000\n"


def test_cpp_class_fields_constructor_initlist_and_methods() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <string>\n"
        "class Counter {\n"
        "public:\n"
        "    int value;\n"
        "    std::string name;\n"
        '    Counter(int start = 0) : value(start), name("c") {}\n'
        "    void add(int x) {\n"
        "        value = value + x;\n"
        "    }\n"
        "    int get() const {\n"
        "        return value;\n"
        "    }\n"
        "    int describe() {\n"
        "        add(2);\n"
        "        int doubled = value * 2;\n"
        "        return get() + doubled;\n"
        "    }\n"
        "};\n"
        "int main() {\n"
        "    Counter c(5)\n"
        "    c.add(3)\n"
        '    std::cout << c.get() << " " << c.value << " " << c.name\n'
        '              << " " << c.describe() << std::endl\n'
        "}\n"
    )

    assert "def __init__(self, start=0):" in generated.source
    assert "def get(self):" in generated.source
    assert _execute(generated) == "8 8 c 30\n"


def test_cpp_class_params_locals_and_this_do_not_collide_with_fields() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "class Box {\n"
        "public:\n"
        "    int value;\n"
        "    int i;\n"
        "    Box(int value) {\n"
        "        this->value = value;\n"
        "    }\n"
        "    int calc(int value) {\n"
        "        return value + this->value;\n"
        "    }\n"
        "    void shadow() {\n"
        "        int value = 100;\n"
        "        value = value + 1;\n"
        "        for (int i = 0; i < 3; i++) {\n"
        "            value = value + i;\n"
        "        }\n"
        "        std::cout << value << std::endl;\n"
        "    }\n"
        "    int sum() {\n"
        "        int total = 0;\n"
        "        for (i = 0; i < 4; i++) {\n"
        "            total = total + i;\n"
        "        }\n"
        "        return total;\n"
        "    }\n"
        "};\n"
        "int main() {\n"
        "    Box box(10)\n"
        "    box.shadow()\n"
        '    std::cout << box.calc(5) << " " << box.value << " " << box.sum() << " "\n'
        "              << box.i << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "104\n15 10 6 4\n"


def test_class_and_methods_can_be_declared_after_callers() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "def make() {\n"
        "    return Point(2, 3)\n"
        "}\n"
        "int main() {\n"
        "    Point p = make()\n"
        "    std::cout << p.x + p.y << std::endl\n"
        "}\n"
        "class Point {\n"
        "public:\n"
        "    int x\n"
        "    int y\n"
        "}\n"
    )

    assert _execute(generated) == "5\n"


def test_struct_with_fields_and_methods_without_constructor() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "struct Counter {\n"
        "    int value\n"
        "    void inc() {\n"
        "        value = value + 1;\n"
        "    }\n"
        "}\n"
        "int main() {\n"
        "    Counter c(7)\n"
        "    c.inc()\n"
        "    std::cout << c.value << std::endl\n"
        "}\n"
    )

    assert "def __init__(self, value=None):" in generated.source
    assert "def inc(self):" in generated.source
    assert _execute(generated) == "8\n"


def test_struct_dinic_program_from_user_file() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "struct Edge {\n"
        "    int to\n"
        "    int cap\n"
        "    int rev\n"
        "}\n"
        "def new_edge(t, c, r) {\n"
        "    e = Edge()\n"
        "    e.to = t\n"
        "    e.cap = c\n"
        "    e.rev = r\n"
        "    return e\n"
        "}\n"
        "def add_edge(graph, u, v, cap) {\n"
        "    forward  = new_edge(v, cap, len(graph[v]))\n"
        "    backward = new_edge(u, 0,   len(graph[u]))\n"
        "    graph[u].append(forward)\n"
        "    graph[v].append(backward)\n"
        "}\n"
        "def bfs(s, t, level, graph, n) {\n"
        "    for(int i = 0; i < n; i++) { level[i] = -1 }\n"
        "    queue = [s]\n"
        "    level[s] = 0\n"
        "    head = 0\n"
        "    while(head < len(queue)) {\n"
        "        u = queue[head]\n"
        "        head = head + 1\n"
        "        for(int i = 0; i < len(graph[u]); i++) {\n"
        "            e = graph[u][i]\n"
        "            if(e.cap > 0 && level[e.to] == -1) {\n"
        "                level[e.to] = level[u] + 1\n"
        "                queue.append(e.to)\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "    return level[t] != -1\n"
        "}\n"
        "def dfs(u, t, f, level, iter, graph) {\n"
        "    if(u == t) { return f }\n"
        "    while(iter[u] < len(graph[u])) {\n"
        "        e = graph[u][iter[u]]\n"
        "        if(e.cap > 0 && level[e.to] == level[u] + 1) {\n"
        "            d = dfs(e.to, t, min(f, e.cap), level, iter, graph)\n"
        "            if(d > 0) {\n"
        "                e.cap = e.cap - d\n"
        "                graph[e.to][e.rev].cap = graph[e.to][e.rev].cap + d\n"
        "                return d\n"
        "            }\n"
        "        }\n"
        "        iter[u] = iter[u] + 1\n"
        "    }\n"
        "    return 0\n"
        "}\n"
        "def dinic(s, t, graph, n) {\n"
        "    flow = 0\n"
        "    INF = 10**18\n"
        "    while(true) {\n"
        "        level = []\n"
        "        for(int i = 0; i < n; i++) { level.append(-1) }\n"
        "        if(!bfs(s, t, level, graph, n)) { break }\n"
        "        iter = []\n"
        "        for(int i = 0; i < n; i++) { iter.append(0) }\n"
        "        while(true) {\n"
        "            f = dfs(s, t, INF, level, iter, graph)\n"
        "            if(f == 0) { break }\n"
        "            flow = flow + f\n"
        "        }\n"
        "    }\n"
        "    return flow\n"
        "}\n"
        "int main() {\n"
        "    n = 0\n"
        "    m = 0\n"
        "    s = 0\n"
        "    t = 0\n"
        "    std::cin >> n\n"
        "    std::cin >> m\n"
        "    std::cin >> s\n"
        "    std::cin >> t\n"
        "    graph = []\n"
        "    for(int i = 0; i < n; i++) { graph.append([]) }\n"
        "    for(int i = 0; i < m; i++) {\n"
        "        u = 0\n"
        "        v = 0\n"
        "        c = 0\n"
        "        std::cin >> u\n"
        "        std::cin >> v\n"
        "        std::cin >> c\n"
        "        add_edge(graph, u, v, c)\n"
        "    }\n"
        "    ans = dinic(s, t, graph, n)\n"
        "    std::cout << ans\n"
        "}\n"
    )

    stdin = "4 5 0 3\n0 1 10\n0 2 5\n1 2 15\n1 3 10\n2 3 10\n"
    assert _execute(generated, stdin=stdin) == "15"


def test_class_without_brace_reports_e1003() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("class Edge\nint main() { return 0; }\n")

    assert excinfo.value.code == "E1003"
    assert "缺少 '{'" in excinfo.value.message


def test_class_missing_closing_brace_reports_e1003() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("struct Edge {\n    int to\nint main() { return 0; }\n")

    assert excinfo.value.code == "E1003"
