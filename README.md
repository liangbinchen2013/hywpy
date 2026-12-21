# hywpy

**hywpy** 是一个把 **C++（g++）与 Python（CPython）缝合在一起**的混合编程工具链：在同一个 `.hywpy` 文件里同时使用 Python 与 C++，由 hywpy 在编译期完成解析、类型校验、`$var` 插值、绑定生成 / 源码转译，再调用 g++ 或 Python 执行。

- **Python 调用 C++**：在 Python 宿主中用 `cpp '''...'''` 嵌入 C++，自动生成 pybind11 扩展并用 g++ 编译。
- **C++ / OI 原生编译**：标准 C++ 写法（指针、STL、结构体、类、模板、Lambda、`bits/stdc++.h` 等）直接交给 g++ 按 C++17 原生编译为独立可执行文件。
- **Python 风格 C++ 转译**：内联 / 花括号 `def`、无分号赋值、`a++` / `a--`、`std::cout` / `std::cin`、Python 冒号缩进控制流等写法会先转译为 Python 再执行，并支持 `compile` 打包为独立 `.exe`。
- **纯 Python / 纯 C++**：`.py` 与 `.cpp` 同样可以直接 `check` / `build` / `run`。
- **独立发行**：`dist/hywpy.exe` 内置完整 CPython 标准库、Tcl/Tk、所有 Python 依赖与 MSYS2 UCRT64 g++ 工具链，目标 Windows x64 电脑**无需安装 Python 或 g++**。
- **友好诊断**：rustc 风格中文错误信息，包含错误码、原文件行列、源码片段、插入符与修复提示。

当前版本：**`0.2.0`**。完整设计草案见 [`docs/technical-design.md`](docs/technical-design.md)（其中 C++ 宿主部分已演进为下文的原生编译 + Python 风格转译方案）。

---

## 目录

- [环境要求](#环境要求)
- [安装与快速开始](#安装与快速开始)
- [支持的模式与自动识别](#支持的模式与自动识别)
- [Python 宿主调用 C++](#python-宿主调用-c)
- [C++ 宿主与 OI 原生编译](#c-宿主与-oi-原生编译)
- [Python 风格 C++ 转译方言](#python-风格-c-转译方言)
- [纯 Python 与纯 C++](#纯-python-与纯-c)
- [CLI 命令参考](#cli-命令参考)
- [独立可执行文件 hywpy.exe](#独立可执行文件-hywpyexe)
- [项目配置 `.hyproj`](#项目配置-hyproj)
- [错误诊断](#错误诊断)
- [运行时兼容层](#运行时兼容层)
- [项目结构](#项目结构)
- [开发与测试](#开发与测试)
- [已知限制与路线图](#已知限制与路线图)

---

## 环境要求

| 使用方式 | 要求 |
|---|---|
| 直接使用 `hywpy.exe` | Windows x64；**无需 Python、无需 g++、无需 MSYS2**（运行时与工具链已打包） |
| 从源码开发 / 安装 | Python 3.10+、g++（支持 C++17；Windows 推荐 MSYS2 UCRT64 g++ 16.x） |
| 重新打包 `hywpy.exe` | 开发环境 + 本机 MSYS2 UCRT64 g++ + PyInstaller（见 [`scripts/build_exe.ps1`](scripts/build_exe.ps1)） |

> 使用独立 `hywpy.exe` 时，Windows 上首次需要编译 C++（`cpp '''...'''` 扩展或原生 C++ 程序）会自动把内置 g++ 工具链解压到用户缓存目录，默认位置 `%LOCALAPPDATA%\hywpy\toolchain\`，可用环境变量 `HYWPY_TOOLCHAIN_CACHE` 覆盖。完整 Python 标准库与 Tcl/Tk 也是首次需要时才解压到 `%LOCALAPPDATA%\hywpy\python\`（可用 `HYWPY_PYTHON_CACHE` 覆盖）。

## 安装与快速开始

### 直接从源码安装

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

运行依赖：`lark`、`jinja2`、`pybind11`、`tomli`（Python < 3.11）。开发依赖额外包含 `pytest`、`pytest-cov`、`ruff`、`build`、`pyinstaller`。

### 创建并运行第一个项目

```bash
hywpy new demo
cd demo
hywpy run main.hywpy
```

输出：

```text
7
[5, 4, 3, 1, 1]
```

`hywpy new` 会生成：

```text
demo/
├── .hyproj
├── main.hywpy
└── include/
```

生成的项目模板是一个 Python 宿主 `.hywpy`：Python 代码中通过 `cpp '''...'''` 嵌入 C++ 函数，hywpy 自动编译 pybind11 扩展并调用。

---

## 支持的模式与自动识别

| 类型 | 典型文件 | 处理方式 |
|---|---|---|
| Python 宿主混合 | `.hywpy`（含 `cpp '''...'''`） | Python 入口 + `cpp` 块自动导出为 pybind11 扩展（g++） |
| 标准 C++ / OI 宿主 | `.hywpy`、`.cpp` | g++ 原生编译为独立可执行文件 |
| Python 风格 C++ 方言 | `.hywpy`、`.cpp`（无分号赋值、Python 列表、内联/花括号 `def` 等） | 先转译为 Python 源码再运行；`compile` 可嵌入 C++ 可执行文件 |
| 纯 Python | `.py` | 直接检查 / 运行；`build` 输出带恒等源码映射的 `main.py` |
| 纯 C++ | `.cpp` | g++ 原生检查 / 编译 / 运行 |

### 宿主判定优先级

1. 命令行 `--host cpp` / `--host python` 强制指定。
2. 最近的 `.hyproj` 中 `mode = "cpp"` / `"python"` 强制指定。
3. `.hyproj` 中显式设置的 `host = "cpp"` / `"python"` 在 `mode = "mixed"` 下生效。
4. 未显式固定宿主时，`.hywpy` 根据内容自动识别：
   - 呈现 C++ 宿主特征（`python '''...'''` 块、`#include`/`#define` 等预处理行、`int main(...)`、`using namespace std;`、`std::...`、`cout <<` / `cin >>`、`class`/`struct` 定义、类型声明、`++`/`--` 等）→ 按 **C++ 宿主**处理；空白或仅包含预处理指令的 `.hywpy` 也归入 C++ 宿主并按空脚本处理（`#include` 与 `main()` 均可省略）；
   - 普通 Python 脚本（含普通 `def`、注释或字符串中提及 C++）仍按 **Python 宿主**处理；
   - C++ 宿主进一步区分标准 C++（原生 g++ 编译）与 Python 风格方言（转译为 Python）。
5. `.py` 始终按 Python 处理；`.cpp` 默认按纯 C++ 处理，若内容含内联 Python `def` 或 `python '''...'''` 块则自动按混合 C++ 宿主处理。
6. 显式 `--host python` 或 `.hyproj` 的 `host = "python"` 会关闭自动识别。

---

## Python 宿主调用 C++

在 Python 宿主代码中用 `cpp '''...'''`（或 `cpp """..."""`）嵌入 C++，块内顶层函数会经过类型校验并自动导出为 Python 函数：

```python
# main.hywpy
import math

cpp '''
#include <algorithm>
#include <functional>
#include <vector>

std::vector<int> sort_desc(std::vector<int> values) {
    std::sort(values.begin(), values.end(), std::greater<int>());
    return values;
}

int add(int a, int b) { return a + b; }
'''

data = [3, 1, 4, 1, 5]
print(add(3, 4))        # 7
print(sort_desc(data))  # [5, 4, 3, 1, 1]
```

### 类型编组

函数参数与返回值必须可跨语言转换，否则报 `E4001` 并定位到原始 `.hywpy` 行列：

| C++ 类型 | Python 类型 |
|---|---|
| `int` / `long` / `long long` / `size_t` 等整数类型，以及 `char` | `int`（`char` 为 `str`） |
| `const char*`（参数与返回值） | `str` |
| `float` / `double` | `float` |
| `bool` | `bool` |
| `std::string` | `str` |
| `std::vector<T>` | `list` |
| `std::map<K, V>`（键为整数、`bool` 或 `std::string`） | `dict` |
| `std::tuple<...>` | `tuple` |
| `std::optional<T>` | `T \| None` |

- 参数支持按值以及 `const T` / `const T&`；返回值支持按值或 `void`。
- 指针、非 const 引用、右值引用、自定义类等暂不支持自动导出，会提示手动编写 pybind11 绑定。
- `main` 函数不会导出；同名导出（含重载）与默认参数会报 `E4003`。
- 顶层函数声明会生成绑定，`namespace` 内函数同时以子模块（如 `ns.mul(...)`）和顶层扁平别名导出，嵌套 namespace 按层级生成子模块（如 `a.b.f(...)` 并保留根/扁平别名）；`const char*` 与 `char` 边界会自动生成安全的适配 lambda。

### 编译期 `$var` 插值

宿主代码顶层的字面量赋值（`int` / `float` / `str` / `bool`）可在 C++ 块中用 `$变量名` 引用，在编译期完成替换：

```python
N = 10
RATE = 2.5
NAME = "hywpy"

cpp '''
int scale(int x) { return x * $N; }
double rate() { return $RATE; }
const char* name() { return $NAME; }
'''

print(scale(5))  # 50
print(rate())    # 2.5
print(name())    # hywpy
```

- 字符串会转义为 C++ 双引号字面量，`bool` 生成 `true` / `false`。
- 变量未在宿主顶层声明 → `E2001`；已声明但不是字面量（如函数调用结果）→ `E2002`。
- 插值是文本替换，请放在表达式位置使用（例如 `return $NAME;`，不要写成 `"$NAME"`）。

---

## C++ 宿主与 OI 原生编译

C++ 宿主支持两种写法，由 hywpy 自动区分：

### 1. 标准 C++ / OI 竞赛写法（原生编译）

只要 C++ 源码是标准写法（语句以 `;` / `{}` 结尾、包含常规 `#include`、没有 Python 方言标记），无论扩展名是 `.hywpy` 还是 `.cpp`，`run` / `check` / `build` / `compile` 都会直接调用 g++ 按 C++17 原生编译：

```cpp
// dijkstra.hywpy  →  hywpy run dijkstra.hywpy
#include <bits/stdc++.h>
using namespace std;

struct Edge { int to, w; };

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n, m;
    if (!(cin >> n >> m)) return 0;
    vector<vector<pair<int, int>>> g(n + 1);
    for (int i = 0; i < m; ++i) {
        int u, v, w; cin >> u >> v >> w;
        g[u].push_back({v, w});
        g[v].push_back({u, w});
    }
    int *dist = new int[n + 1];
    fill(dist, dist + n + 1, INT_MAX);
    priority_queue<pair<int, int>, vector<pair<int, int>>, greater<pair<int, int>>> pq;
    dist[1] = 0;
    pq.push({0, 1});
    while (!pq.empty()) {
        auto [d, u] = pq.top();
        pq.pop();
        if (d != dist[u]) continue;
        for (auto [v, w] : g[u]) {
            if (dist[v] > d + w) {
                dist[v] = d + w;
                pq.push({dist[v], v});
            }
        }
    }
    cout << dist[n] << '\n';
    delete[] dist;
    return 0;
}
```

因此完整支持 g++ C++17 的标准语义：指针与动态内存（`new` / `delete`）、数组、引用、`std::vector` / `map` / `set` / `queue` / `priority_queue` / `stack` / `deque` / `string`、STL 算法（`sort` / `lower_bound` / `unique` 等）、`struct` / `class`、模板、Lambda、重载、`#define int long long`、`bits/stdc++.h`、`ios::sync_with_stdio(false)` 等。

- `run`：g++ 原生编译到 `.hywpycache/build/<文件名>/` 并执行，结束后清理缓存目录。
- `check`：调用 g++ `-fsyntax-only`，不产生编译产物。
- `build`：生成原生可执行文件（默认 `build/<文件名>/<文件名>.exe`）。
- `compile`：生成独立原生 `.exe`，输出目录只包含 exe，不附带 Python 运行时文件。
- `.hywpy` 会被 g++ 以 `-x c++` 强制按 C++ 处理；`.cpp` 与之等价。
- g++ 默认使用项目配置中的 `[cpp]`（`standard = "c++17"`、`flags = ["-O2", "-Wall"]`、`includes` 等）。

### 2. Python 风格 C++ 方言（转译为 Python）

如果 C++ 宿主中出现内联/花括号 Python `def`、`python '''...'''` 块、Python 列表赋值 `arr = []`、无分号 Python 风格语句或 Python 冒号缩进控制块等标记，会自动按 Python 风格方言处理：编译期转译为 Python 源码再执行。

```cpp
// counter.hywpy  →  hywpy run counter.hywpy
#include <iostream>

int main() {
    def add(a, b):            // Python def 直接嵌入
        return a + b
    a = 0
    a++;
    a--;
    a++;
    std::cout << a << std::endl;          // 1
    std::cout << add(3, 5) << std::endl;  // 8
    return 0;
}
```

输出 `1`、`8`。转译后的 `main.py` 类似：

```python
def add(a, b):
    return a + b


a = 0
a += 1
a -= 1
a += 1
print(a)
print(add(3, 5))
```

#### 无头文件、无 `main` 的脚本写法

`#include` 等预处理指令与 `int main() { ... }` 在方言中都可以省略：顶层语句会按源码顺序直接转译为 Python 顶层代码执行，函数/类定义仍会按需提升。例如：

```cpp
// hello.hywpy  →  hywpy run hello.hywpy
def add(a, b):
    return a + b

a = 0
a++
std::cout << add(a, 5) << std::endl
```

无需写 `#include <iostream>` 或 `int main()`，输出 `6`。顶层同样支持 `if` / `for` / `while`、`class` / `struct`、`std::cin`（写 `std::cin >> x` 即可）等；需要时仍可保留 `#include` 和 `int main()`，与顶层脚本代码并存。顶层 `return 0` 会被忽略（不产生输出/不以错误退出），顶层 `return 非零表达式` 作为程序退出码。

方言模式的命令行为：

- `check`：转译为 Python 并做语法校验，错误行列映射回原 `.hywpy` / `.cpp`。
- `run`：转译后由 Python 解释器直接运行 `main.py`（不需要 g++），结束后清理 `.hywpycache/`。
- `build`：输出 `main.py` 与 `main.py.map`。
- `compile`：把转译后的 Python 脚本嵌入 C++ 可执行文件（`pybind11::embed` + g++），并在输出目录放置便携 Python 运行时，使生成的 `<文件名>.exe` 在目标机器上脱离系统 Python 运行。

详细方言支持范围见下一节。

---

## Python 风格 C++ 转译方言

以下写法仅针对上述 Python 风格方言；需要完整 C++ 语义、指针、STL 或高性能时请直接写标准 C++（会自动原生编译）。

### Python 代码块与函数

- 内联 `def 名称(...):`（按缩进识别函数体，支持单行套件）。
- C++ 大括号风格 `def 名称(...) { ... }`（函数体按 C++ 转译规则展开为 Python）。
- 显式 `python '''...'''` / `python """..."""` 块。
- 内联/花括号方言函数与显式 `python` 块按源码行号顺序输出执行。
- 内联 `def` 名称提升说明：冒号缩进 `def`（含单行套件 `def f(): g += 1; return g`、`main` 内定义及顶层定义）同样会被提取、函数提升并在修改顶层变量时自动生成 `global`；函数参数和内部局部变量不会误加 `global`。

### 变量、表达式与运算符

- `a = 0` 定义 Python 变量；C++ 声明 `int a = 0;`、`long long big = 100`、`char ch = 'A'`、`double rate = 2.5;`、`bool ok = true;`、`std::string s = "hi";`、`std::vector<int> v = {1, 2, 3};` 会去掉类型并保留初值；支持同一条声明中的多个变量（如 `int a = 1, b = 2;`）。
- 无初值声明按类型给出默认值：整数 → `0`，浮点 → `0.0`，`bool` → `False`，字符串 → `""`，`vector`/`deque` → `[]`，`map`/`set` → `{}`；`std::vector<int> a(5)` / `b(4, 7)` 与嵌套 `{{1, 2}, {3, 4}}` 初始化同样可用。
- 语句结尾分号可写可不写；支持 Python 字面量与表达式（`arr = []`、`tree = [0] * (4 * n)`、`arr.append(x)`）。
- 支持 C 风格定长/多维数组 `int a[10]`、`int m[2][3] = {{1, 2, 3}, {4, 5, 6}}`、`int a[] = {1, 2}`（底层为嵌套 `vector`）；支持基本指针、引用别名与动态分配：`int *p = &x; *p = 7; (*p)++; int &r = x; int *q = new int(3); delete q;`（指针别名与基础解引用语义；不做完整指针算术）。
- 支持基础类型别名 `typedef long long ll;` / `using ll = long long;`，以及简单枚举 `enum Color { RED, GREEN = 5, BLUE };`（`Color::GREEN` 与 `GREEN` 均可用）。
- 支持对象式宏 `#define N 100`、`#define LIMIT N + 2`（可嵌套展开；函数式宏不展开）；`INT_MAX` / `LLONG_MAX` / `EOF` / `CLOCKS_PER_SEC` / `RAND_MAX` / `M_PI` 等常用常量可直接使用。
- STL 方言容器：`vector` 支持 `push_back` / `pop_back` / `size` / `empty` / `front` / `back` / `clear` / `resize` / `assign` / `at` / `erase(idx)` / `insert(idx, x)`，`set` 支持确定性有序遍历、`insert` / `erase` / `count` / `size`，`map` 缺失键默认值为 `0`、遍历按键排序并支持 `count` / `erase` / `at`；新增 `deque`（`push_front` / `pop_front`）、`list`、`queue`（`push` / `pop` / `front` / `back`）、`stack`（`push` / `pop` / `top`）、`priority_queue`（默认大根堆；`greater<int>` 为小根堆，支持 `pair`）、`multiset`、`unordered_map`、`unordered_set`、`pair`（`.first` / `.second`，可 `std::make_pair` 与排序）、`bitset<N>`（`set` / `reset` / `flip` / `test` / `count` / `to_string` / 下标）。
- 方言算法与数值：`std::sort(v.begin(), v.end())` / `std::sort(..., greater<int>())` / `less<int>()`、`std::swap`、`std::max` / `std::min` / `std::abs`、`std::reverse`、`std::fill`、`std::count`、`std::find`、`std::accumulate`、`std::iota`、`std::lower_bound` / `std::upper_bound`（返回下标，配合 `- v.begin()` 写出标准写法）、`std::unique`（含 `v.erase(unique(v.begin(), v.end()), v.end())`）、`next_permutation` / `prev_permutation`、`std::gcd` / `std::lcm`；`sqrt` / `pow` / `fabs` / `floor` / `ceil` / `round` / `log` / `exp` / `sin` / `cos` 等数学函数与 `std::mt19937` / `uniform_int_distribution` / `rand` / `srand` 随机数。
- `std::string` 为可变字符序列，支持 `s[i] = 'Z'`、`+=`、`+`、比较、范围 `for` 引用修改，以及 `append` / `insert` / `erase` / `replace` / `compare` / `clear` / `at` / `c_str` / `rfind` / `resize` / `substr` / `find` / `empty` / `size` / `length` / `std::string::npos`；`char` 为数值型字符包装（支持 `'B' - 'A'`、自增自减、`(int)c`、`(char)66`）。
- 显式 `std::abs` / `std::max` / `std::min` / `std::to_string` / `.size()` / `.length()` 与 `cout` 输出使用受保护的内建调用，不会被用户定义的同名函数（如 `abs`、`str`、`len`、`print`）遮蔽。
- `a++` / `++a` / `a--` / `--a` 作为语句转成 `+=` / `-=`；支持数组/容器下标左值（如 `arr[0]++`、`++arr[1]`）并支持其作为表达式使用（`int x = arr[0]++`、`std::cout << ++v[1]`）；标量增量表达式使用海象运算符保持先取值后自增语义。
- 整数 `/`、`%`、`/=`、`%=` 按 C++ 语义向零截断（`-7 / 2 == -3`、`-7 % 2 == -1`），浮点运算保持正常除法；表达式中的 `//`（如 `mid = (l + r) // 2`）仍识别为 Python floor 除法，独立行/末尾的 `//` 是注释。
- `true` / `false` / `nullptr` / `NULL` → `True` / `False` / `None`；`&&` / `||` / `!` → `and` / `or` / `not`；三元 `cond ? a : b`（可嵌套）→ 条件表达式；支持 C 风格数值/字符转换（如 `(int)c.size()`）。
- `std::string(...)`（可变字符串包装） / `std::to_string(...)`（等价 `str`）与 `v.size()` / `s.length()`（等价 `len`）均通过受保护内建/运行时辅助调用；`std::vector<int>{...}` → Python 列表。
- 支持 C++ 块作用域：`if` / `else` / `while` / `for` 体与独立 `{ ... }` 内声明的变量（如 `int x = 2`）使用独立绑定，不覆盖外层/全局变量；循环变量与范围 `for` 变量同样不会污染外层。
- `py::call("名称", args...).cast<T>()` → `名称(args...)`（兼容早期 `python` 块示例写法）。

### 输入输出

- `std::cout << x << " " << y << std::endl;`（或 `cout`）转成 `print(...)`：多个 `<<` 项用 `sep=""` 连接，`endl` 换行；没有 `endl` 时使用 `end=""` 保持 C++ 不换行行为。`bool` 输出 `1`/`0`，整数值的浮点输出不带 `.0`（如 `3.0` → `3`），与 C++ `ostream` 默认格式一致；`endl` 在链中间时拆分输出；`flush` / `ends` 被忽略。支持 `fixed` / `scientific` / `setprecision(n)` / `setw(n)` / `hex` / `oct` / `dec` 等操控符（`<iomanip>`）。
- `std::cin >> a >> b;`（或 `cin`）转成 `hywpy.runtime.cin` 读取，按变量类型选择 `read_int()` / `read_float()` / `read_bool()` / `read_token()`；`bool` 输入支持 `true` / `false` / `1` / `0`；支持 `while (cin >> x)` / `while (fin >> x)` 流条件与 `getline(cin, s)` / `std::getline(fin, s)`（含 `while (getline(fin, line))`）、`cin.ignore()` / `cin.get()`。

### 文件读写、C 标准库与系统/时间

- 文件流：`std::ifstream` / `std::ofstream` / `std::fstream` 的构造与 `open` / `close` / `is_open` / `eof` / `fail` / `good` / `std::getline`；`fin >> x >> s;` 链式读取（含 `while (fin >> x)`）、`fout << x << std::endl;` 链式写入（支持 `fixed`/`setprecision`）；`std::stringstream` / `istringstream` / `ostringstream`（`<<`、`>>`、`str()`，`istringstream(s)` 从头读取）。
- `freopen("in.txt", "r", stdin)` / `freopen("out.txt", "w", stdout)` 重定向标准输入输出；`FILE *fp = fopen(...)`、`fclose`、`fprintf`、`fgets`、`fputs`、`fscanf`、`printf`、`scanf`、`sprintf`、`sscanf`、`gets`（文本模式；`"rb"`/`"wb"` 等去 `b` 处理）。
- 系统/时间/睡眠：`Sleep(ms)`、`sleep(秒)`、`usleep(微秒)`、`std::this_thread::sleep_for(std::chrono::milliseconds(n))`（以及 `seconds` / `microseconds` / `nanoseconds` / `minutes` / `hours` 与 `100ms` 字面量风格）、`std::chrono::steady_clock::now()` / `duration_cast<milliseconds>(end - start).count()`、`clock()` / `CLOCKS_PER_SEC`、`system(...)`、`getenv(...)`、`time(...)`、`exit(...)` / `assert(...)`。
- C 库：`strlen` / `strcmp` / `strncmp` / `strcpy` / `strncpy` / `strcat` / `memset` / `memcpy`、`isdigit` / `isalpha` / `isalnum` / `isspace` / `isupper` / `islower` / `tolower` / `toupper`、`atoi` / `atoll` / `atof` / `stoi` / `stoll` / `stod`。

### 控制流

- C++ 风格：`if (...) { ... } else if (...) { ... } else { ... }`、`while (...) { ... }`、`for (int i = 0; i < n; i++) { ... }`、值形式范围 `for (auto x : values) { ... }`、`break` / `continue`；支持单语句体（不写大括号）。范围 `for` 引用形式 `for (auto& x : values)` / `for (int& x : v)` / `for (char& c : s)` 会按引用写回容器（通过索引别名实现），`const auto&` 等等价只读遍历。
- Python 冒号缩进风格：`for i in range(1, a):`、`if 条件:` / `elif 条件:` / `else:`、`while 条件:`，可互相嵌套，也支持单行套件 `if score > 20: score += 1`。
- 简单 `for` 头部会转成 Python `range(...)`（支持多变量初始化与多步进，如 `for (int i = 0, j = 3; i < j; i++, j--)`、步长为 2、双精度浮点循环）；复杂条件（如 `i < (n + 1) / 2`）会退化为 `while` + 初始化/步进语句。支持 `do { ... } while (条件);`（等价 `while True` + 条件退出）与 `switch (x) { case 1: ... break; default: ... }`（翻译为 `if/elif/else`，每个 `case` 独立分支，不支持 C++ 的 case 贯穿 fallthrough）。
- `switch`、`do...while`、`typedef`/`using` 类型别名与简单 `enum` 已支持；`template`、`union`、`namespace` 以及继承等仅面向原生 C++ 的构造在方言中会报清晰的 `E1003`，提示改用标准 C++ 写法（自动原生编译）。

### `class` / `struct`（方言）

- 支持 `class Name { ... }` 与 `struct Name { ... }`（末尾 `;` 可选）：字段可写 `int x;`、`int x = 5` 或逐行无分号声明；`public:` / `private:` / `protected:` 访问标签会被忽略。
- 只有字段没有显式构造函数时会自动生成 `__init__(self, field=None, ...)`：不传参时按类型默认（`0` / `0.0` / `False` / 空字符串 / 容器），也支持按位置传参，如 `Edge()`、`Edge(v, cap, rev)`；无显式构造的带方法类同样会生成默认构造。
- 支持显式 Python 风格 `def __init__(self, ...) { ... }` 与 C++ 风格构造函数 `Name(params) : field(expr), ... { ... }`（含成员初始化列表），以及析构函数 `~Name()`（映射为 `__del__`）。
- 支持 Python 风格 `def method(self, ...) { ... }` 与 C++ 风格 `返回类型 method(params) { ... }`（可带 `const` / `noexcept` / `override` / `final`）；方法内可直接引用字段或方法名（自动解析为 `self.`），也支持 `this->field`；形参、局部变量与循环变量会正确遮蔽同名字段，不会误改字段。
- 支持按值对象声明 `Edge e`、`Edge e(args)`、`Edge e = Edge(args)`，以及字段读写与方法调用；类定义即使写在调用函数之后也会自动提升到调用之前。
- 限制：不支持继承（`class D : public B`）、虚函数/重载/模板类/静态成员等，这类写法请使用标准 C++ 原生编译。

### 函数

- `main(...)` 展开为 Python 顶层代码；`main(int argc, char** argv)` 自动注入 `argc = len(sys.argv)` 与 `argv = sys.argv`，其中 `argv[0]` 指向原始 `.hywpy` / `.cpp` 源文件路径。
- 其他 `返回类型 名称(参数) { ... }`、`返回类型 名称(参数):` 缩进函数体与 `def 名称(参数) { ... }` 转成 Python `def`（忽略 C++ 类型、保留默认参数值），支持 `return` 与 `void` 函数。
- 函数定义即使写在 `main` 之后也会自动提升到调用之前；方言函数（包括冒号缩进内联 `def`）修改顶层变量时会自动生成 `global`，但带类型声明的函数局部变量（如 `void shadow(){ int counter = 100; ... }`）不会被误判为全局。

### 插值与诊断

- 显式 `python '''...'''` 块支持 C++ 宿主顶层字面量声明的 `$var` 插值（`E2001` / `E2002`），既支持带类型的 `const int N = 10;`，也支持顶层无类型字面量赋值 `K = 3`；内联 `def`（`def f(x) { ... }` 或 `def f(x): ...`）同样支持 `$var` 字面量插值。插值扫描会跳过 C++ `//` / `/* ... */` 注释与 Python `#` 注释中的内容，不再因注释里的 `$UNDEF` 误报 `E2001`。
- `#include` 等预处理行与 `using namespace std;` 被忽略；简单的对象式 `#define` 宏会被展开；C++ 注释被丢弃。
- 转译无法处理的写法报 `E1003`（带原始行列、源码片段与插入符）；括号不匹配时会区分圆括号 `()`、方括号 `[]` 与大括号 `{}`，指出未闭合的括号位置并提示实际遇到的结束符；转译结果与 Python 代码块的语法错误报 `E1002` 并映射回原文件行号。
- C++ 宿主没有 `main()` 要求：省略 `int main()` 时，顶层语句按顺序执行；空文件或仅含 `#include` 的 `.hywpy` 也是合法的空脚本（正常退出，无输出）。需要兼容旧式 C++ 程序时仍可写 `int main() { ... }`。
- 运行期 Python 异常（`NameError` / `TypeError` / `IndexError` 等）由 CLI 统一格式化为 `error[E6001]` 诊断，不输出内部堆栈或 `.hywpycache` 路径；`hywpy compile` 生成的嵌入可执行文件同样输出 `E6001`，并在 Windows 上转换为与 CLI 一致的 ANSI/CP936 控制台编码（消除重定向/中文环境乱码）。

---

## 纯 Python 与纯 C++

- `.py`：直接执行原文件；`check` 做语法检查；`build` 输出带恒等源码映射的 `main.py` 与 `main.py.map`。
- `.cpp`：调用 g++ 原生编译；`check` 使用 `g++ -fsyntax-only`，`build` 生成原生可执行文件，`run` 编译后执行并转发参数与退出码，`compile` 输出独立 `.exe`。
- `[cpp]` 的 `flags` / `includes` / `standard` / `compiler` 同样对原生 C++ 生效。

---

## CLI 命令参考

```bash
hywpy --version
hywpy info
hywpy new <name>
hywpy check <file> [--host cpp|python|mixed]
hywpy build <file> [-o <dir>] [--host cpp|python|mixed]
hywpy compile <file> [-o <dir>] [--host cpp|python|mixed]
hywpy run [--host cpp|python|mixed] <file> [args...]
```

| 命令 | 行为 |
|---|---|
| `hywpy new <name>` | 创建项目骨架（`.hyproj`、`main.hywpy`、`include/`） |
| `hywpy check <file>` | 按模式做语法 / 类型 / 转译检查，不写任何产物：标准 C++ 与纯 C++ 调用 `g++ -fsyntax-only`；Python 风格 C++ 宿主先转译为 Python 再检查；Python 宿主完成类型校验与 Python 语法检查 |
| `hywpy build <file>` | Python 宿主：生成 `main.py`、`main.py.map`、`_hywpy_ext.cpp` 并编译扩展；标准 C++ / 纯 C++：编译原生可执行文件；Python 风格 C++ 宿主：转译输出 `main.py` 与 `main.py.map`。默认输出到 `build/<文件名>/` |
| `hywpy compile <file>` | 标准 C++ / 纯 C++：直接编译为独立原生 `.exe`；Python 风格 C++ 宿主：转译后生成嵌入 Python 的 C++ 包装并编译为 `.exe`，同时在输出目录放置便携 Python 运行时（`python313.dll`、`python313.zip`、`DLLs/`、`tcl/`、`python313._pth` 等）；Python 宿主不支持 `compile`（报 `E3005`）。默认输出到 `build/<文件名>/` |
| `hywpy run <file>` | 构建后立即执行入口（Python 宿主 / Python 风格 C++ 宿主用 Python 运行 `main.py`，标准 C++ / 纯 C++ 直接运行原生可执行文件）；默认构建产物在 `.hywpycache/build/<文件名>/`，`args...` 原样传给程序。执行结束后自动删除 `.hywpycache/`（以及旧名 `.hywcache/`） |
| `hywpy info` | 显示 hywpy / Python / 平台信息 |

补充说明：

- `build` 默认目录为项目根目录（`.hyproj` 所在目录）或源文件目录下的 `build/<文件名>/`；`-o` 可覆盖。
- `run` 的默认构建目录为 `.hywpycache/build/<文件名>/`；除纯 Python 直接执行外，`run` 完成后都会清理缓存目录。
- `compile` 的标准 C++ 产物只有一个 `<文件名>.exe`；Python 风格方言的 `compile` 产物需要同目录的便携 Python 运行时文件一起运行（输出目录已自动准备好）。
- `build` 按「源文件内容 + 有效 `.hyproj` 配置 + hywpy 版本 + 宿主 / 模式 + Python 扩展后缀 + 模块名」计算内容哈希并缓存到 `.hywpycache/<hash>/`（`compile` 使用独立的 `host = "cpp-compile"` / `cpp-native` 缓存，不会与旧产物混淆）。

---

## 独立可执行文件 `hywpy.exe`

仓库不直接跟踪二进制文件；在已安装开发依赖的环境中执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

产物为 `dist\hywpy.exe`（PyInstaller 单文件控制台程序，当前约 **73 MB**），适合作为 GitHub Release 附件发布。它打包了：

- **完整 CPython 3.13 标准库**：`python_lib.zip`（排除系统 Python 的 `site-packages` 与 `test`）、`DLLs/` 扩展模块（`_sqlite3`、`_ssl`、`_decimal`、`_tkinter`、`_ctypes`、`_lzma`、`_bz2`、`_socket` 等及其依赖 DLL）与 `tcl.zip`（Tcl/Tk 8.6 数据）。
- **完整 MSYS2 UCRT64 g++ 16.1.0 工具链**：`toolchain/toolchain.zip`，包含 `g++.exe`、`cc1plus.exe`、`collect2.exe`、`as.exe`、`ld.exe`、C/C++/Win32 头文件、CRT 对象、`libstdc++.a` / `libgcc*` / Windows 导入库、工具链运行所需 DLL，以及供 pybind11 扩展编译使用的 Python `Include/` 头文件与 `python313.lib`、`python3.lib`。
- **全部运行依赖**：`hywpy`（全部子模块、语法、模板、`hywpy.runtime`）、`lark`、`jinja2`、`markupsafe`、`pybind11`、`packaging`。

**懒解压与缓存**：`python_lib.zip`、`tcl.zip`、`toolchain.zip` 只在首次真正需要时解压到用户缓存目录，之后直接复用：

- 默认缓存目录：`%LOCALAPPDATA%\hywpy\python\` 与 `%LOCALAPPDATA%\hywpy\toolchain\`；
- 可用 `HYWPY_PYTHON_CACHE` / `HYWPY_TOOLCHAIN_CACHE` 覆盖；
- `--version`、`info`、`new`、纯 Python 与 Python 风格转译不会解压 g++；
- 首次 C++ 编译（`cpp '''...'''` 扩展或原生 C++）才解压 g++ 工具链并临时加入子进程 `PATH`；
- 首次导入 `tkinter` / `_tkinter` 才解压 `tcl.zip` 并设置 `TCL_LIBRARY` / `TK_LIBRARY`。

使用方式：将 `hywpy.exe` 复制到任意目录即可使用：

```powershell
hywpy.exe --version
hywpy.exe new demo
hywpy.exe run demo\main.hywpy
hywpy.exe run main.hywpy
hywpy.exe compile main.hywpy -o out
hywpy.exe run --host cpp app.hywpy
```

已离线验证：在仅保留 `C:\Windows\System32;C:\Windows` 的 `PATH`（无 `python`、无 `g++`）与全新空缓存下，标准 C++ / OI 程序、Python 风格方言、纯 Python 标准库脚本（`sqlite3` / `ssl` / `tkinter` / `logging.handlers` / `email.mime.text` / `asyncio` 等 100 个模块）、`new` + `run`（Python 宿主编译 pybind11 扩展）以及 `compile` 生成的 `.exe` 均可正常运行。

打包版本绑定 Windows x64 / CPython 3.13（扩展后缀 `.cp313-win_amd64.pyd`）/ MSYS2 UCRT64 g++ 16.1.0；更换 Python 或 g++ 版本后请重新运行打包脚本（可用 `-Gpp <路径>` 指定 g++）。

---

## 项目配置 `.hyproj`

查找规则：从源文件所在目录向上逐级查找最近的 `.hyproj`。示例：

```toml
[project]
name = "demo"
mode = "mixed"          # cpp | python | mixed
host = "python"         # mixed 模式下的入口宿主；显式设置会关闭内容自动识别

[cpp]
standard = "c++17"
compiler = "g++"
flags = ["-O2", "-Wall"]
includes = ["./include"]

[python]
version = ">=3.10"
packages = []

[bridge]
exceptions = "propagate"   # propagate | wrap
gil = "auto"               # auto | manual
```

- `[cpp].flags` 会传给 g++；`[cpp].includes` 的相对路径相对于 `.hyproj` 所在目录解析。
- 未知配置项、类型错误、非法取值会报 `E3003`；配置文件无法读取或 TOML 语法错误报 `E3002`。
- `[python]` 与 `[bridge]` 字段已可解析，其中 `[bridge]` 的 GIL / 异常策略将在后续版本接入生成代码。

---

## 错误诊断

错误输出到 stderr，采用 rustc 风格：

```text
error[E4001]: 不支持的跨语言类型 'int*'（函数 'get' 的返回类型）: 指针无法自动转换
  --> main.hywpy:2:1
   |
 2 | int* get() { return nullptr; }
   | ^^^^
   |
   = 提示: 指针需要在 pybind11 中手动编写绑定（例如 return_value_policy::reference）
```

| 错误码 | 含义 |
|---|---|
| `E1001` | 未预期的字符 / token（Lark 解析失败、嵌入块缺少结束符） |
| `E1002` | Python 宿主 / 嵌入 Python 块 / 内联 Python `def` / C++ 宿主转译结果的 Python 语法错误（行列映射回原文） |
| `E1003` | C++ 宿主转译失败（括号不匹配、`do...while`、控制语句格式错误、孤立 `else`、不支持的复合声明等） |
| `E2001` | 未声明的 `$变量` 插值 |
| `E2002` | `$变量` 不是字面量，无法在编译期确定值 |
| `E3001` | 源文件不存在或无法读取 |
| `E3002` | 配置文件不存在 / 无法解析 |
| `E3003` | 配置项非法或取值无效 |
| `E3004` | 无法根据扩展名判断宿主语言 |
| `E3005` | 不支持的运行模式，或程序无法启动 / 产物写入失败 |
| `E3006` | 项目骨架目录已存在或无法创建 |
| `E4001` | 不支持的跨语言类型（指针、引用、自定义类型等） |
| `E4003` | 重复导出函数名 / 不支持重载自动绑定 / 默认参数 |
| `E5001` | g++ 编译失败（Python 宿主绑定扩展、纯 C++ / 原生 C++ 宿主，以及库内保留的原生嵌入路径） |
| `E5002` | 找不到或无法启动 C++ 编译器 / 内置工具链解压失败 |
| `E6001` | 程序运行期错误（Python 异常、用户中断等；输出类型与消息，不输出内部堆栈） |

---

## 运行时兼容层

`hywpy.runtime` 提供 C++ 风格的 I/O 兼容层，可供 Python 代码直接使用：

```python
from hywpy.runtime import cin, cout, endl, flush

cout << "hello" << " " << 42 << endl
name = cin.read_token()
age = cin.read_int()
```

- `cout << x` 支持链式输出，`bool` 按 C++ 默认格式输出为 `1` / `0`；`endl`、`ends`、`flush` 可作为流操纵符。
- `cin` 按空白分词，提供 `read_token()`、`read_tokens(n)`、`read_int()`、`read_float()`、`read_bool()`；EOF 抛 `EOFError`，解析失败抛 `ValueError`。
- Python 风格方言中的 `std::cin >> x` / `std::cout << x` 会接入上述运行时；标准 C++ 扩展与原生 C++ 程序直接使用标准 `std::cin` / `std::cout`。

---

## 项目结构

```text
hywpy/
├── pyproject.toml              # hatchling 打包、依赖、ruff / pytest 配置
├── README.md
├── docs/
│   └── technical-design.md     # 技术设计文档（历史设计草案）
├── src/hywpy/
│   ├── __init__.py             # 版本号（动态读取）
│   ├── __main__.py             # python -m hywpy 入口
│   ├── cli.py                  # new / check / build / compile / run / info 与宿主识别
│   ├── builder.py              # check / build / compile 编排、语法映射
│   ├── codegen.py              # 生成 Python 入口与 source map
│   ├── cache.py                # 内容哈希缓存（.hywpycache）
│   ├── runtime_bundle.py       # 为 compile 输出目录放置便携 Python 运行时
│   ├── frozen.py               # 冻结版 hywpy.exe 运行时引导（懒解压标准库/Tcl/Tk）
│   ├── toolchain.py            # 冻结版内置 g++ 工具链懒解压与 PATH 激活
│   ├── config.py               # .hyproj 解析与宿主语言解析
│   ├── errors.py               # 错误码与 rustc 风格诊断格式化
│   ├── frontend/
│   │   ├── grammar.lark        # Lark 语法（单一事实来源）
│   │   ├── parser.py           # 解析为 Module / HostCode / EmbedBlock
│   │   ├── splitter.py         # 按语言拆分宿主片段与嵌入块
│   │   ├── ast_nodes.py        # AST 节点
│   │   ├── inline_python.py    # 提取 C++ 宿主中的内联 Python def
│   │   ├── cpp_transpile.py    # C++ 宿主 → Python 源码转译器
│   │   └── interpolation.py    # $var 编译期插值
│   ├── bridge/
│   │   ├── marshalling.py      # 类型编组规则与校验
│   │   ├── cpp_scan.py         # 顶层 C++ 函数签名扫描
│   │   ├── binding_gen.py      # 生成 pybind11 模块源码（Python→C++）
│   │   ├── embed_gen.py        # 生成嵌入 Python 的原生宿主 C++ 源码
│   │   └── script_embed_gen.py # 生成嵌入转译后 Python 脚本的 C++ 可执行源码
│   ├── backends/
│   │   └── cpp_backend.py      # 调用 g++ 编译扩展 / 可执行文件 / 纯 C++
│   ├── runtime/
│   │   └── io.py               # cout / cin / endl / ends / flush
│   └── templates/              # Jinja2 模板（绑定、嵌入、项目骨架）
├── packaging/
│   └── hywpy_entry.py          # PyInstaller 打包入口
├── scripts/
│   ├── build_exe.ps1           # 一键构建 dist/hywpy.exe（打包 Python + g++）
│   ├── pack_directory.py       # 把标准库/Tcl/Tk 目录压成带版本号的 zip
│   └── stage_toolchain.py      # 从 MSYS2 UCRT64 提取最小独立 g++ 工具链并压缩
└── tests/                      # 单元测试、编译集成测试、端到端测试
```

---

## 开发与测试

```bash
ruff check .
ruff format --check .
pytest
pytest --cov=hywpy --cov-report=term-missing
python -m build
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

- 当前共 **541 个测试**通过，整体行覆盖率约 **81%**（目标 ≥ 80%）；无 g++ 的环境会自动跳过编译类用例。
- 测试覆盖前端解析/插值/内联 `def` 提取（含注释跳过）、C++ 宿主 → Python 转译（变量、长整型/字符/可变字符串、自动 `global`、块作用域与循环变量作用域、函数提升、`class`/`struct` 字段与方法、`this->`、省略头文件与 `main` 的顶层脚本、`typedef`/`using`/`enum`、对象式宏、数组/指针/引用、`switch`/`do...while`、文件流与 `freopen`/C stdio、`stringstream`、`Sleep`/`sleep_for`/`chrono`、STL 容器与算法、字符串辅助、整数截断除模、输入输出格式化、错误行号映射）、类型编组（`const char*`、`char`、`size_t` 等）、绑定生成（单层/嵌套命名空间子模块与适配 lambda）、g++ 真实编译导入扩展、原生嵌入生成器、标准 C++ / OI 原生编译（STL、指针、结构体、`bits/stdc++.h`）、`compile` 生成独立可执行文件与便携 Python 运行时、`run` 清理缓存与友好运行期错误、冻结运行时引导、内置 g++ 工具链解压缓存、缓存命中与端到端 CLI 子进程测试。
- 重新打包 `hywpy.exe` 需要本机安装 MSYS2 UCRT64 g++（`scripts/stage_toolchain.py` 负责精简并压缩工具链）。
- 提交约定：小步原子提交，每个提交自洽并通过测试，新功能附带测试，使用 Conventional Commits（如 `feat(cli): ...`、`fix(frontend): ...`、`build: ...`、`docs: ...`）。

---

## 已知限制与路线图

**已知限制**

- Python 风格 C++ 方言是为脚本式混合写法提供的转译子集，不追求完整 C++ 语义：模板、Lambda、运算符重载、继承、完整指针算术、自定义 `<<`/`>>` 流、函数式宏等请直接使用标准 C++ 写法（会自动走原生 g++ 编译）。`switch` 已支持但每个 `case` 独立分支，不做 fallthrough；`do...while`、`typedef`/`using` 别名、简单 `enum` 已支持。
- 方言函数参数均为 Python 调用/引用传递：按值声明的 `std::vector` / `std::map` / `std::string` 形参在函数内修改时会影响调用方实参，数组、字符串、映射不会自动按值复制；需要完整 C++ 值语义或性能时请使用标准 C++ 原生编译（或手动复制参数）。
- 内联 Python `def` / 显式 `python` 块已支持 `$var` 字面量插值；仅顶层的字面量赋值可用于插值（非常量表达式会报 `E2002`）。
- `hywpy compile` 仅支持标准 C++ / 纯 C++ 与 Python 风格 C++ 宿主，不支持 Python 宿主模块（报 `E3005`）。
- `hywpy.exe` 当前面向 Windows x64、CPython 3.13 与 MSYS2 UCRT64 g++ 16.1.0；内置工具链包含 C++ 标准库与 Windows 系统 API 导入库，不包含第三方 C++ 库。
- `[bridge]` 的 GIL / 异常策略字段已可解析，尚未接入生成代码。

**路线图**

- [x] 项目脚手架、依赖、CLI 骨架
- [x] `.hyproj` 配置解析与宿主语言推断
- [x] Lark 前端、嵌入块解析与拆分
- [x] 类型编组校验与 `$var` 编译期插值
- [x] pybind11 绑定代码生成、g++ 编译后端
- [x] Python 入口生成、source map、内容哈希缓存
- [x] `hywpy new / check / build / run`
- [x] C++ 宿主转译为 Python 执行
- [x] 标准 C++ / OI 竞赛写法原生 g++ 编译（指针、STL、结构体、模板、Lambda、`bits/stdc++.h` 等）
- [x] C++ 宿主自动区分标准 C++ 原生编译与 Python 风格转译
- [x] 方言函数自动 `global`、Python 冒号缩进控制流、大括号 `def`、`class` / `struct` 字段与方法、嵌套下标自增、`char` 整数提升与内建防遮蔽
- [x] 方言支持省略 `#include` 与 `int main()` 的顶层脚本写法
- [x] 方言文件读写（`ifstream`/`ofstream`/`fstream`/`stringstream`/`freopen`/C stdio）、`Sleep`/`sleep_for`/`chrono`、随机数与常用 STL 容器/算法
- [x] 方言数组/基本指针与引用/`new`/`delete`、`switch`/`do...while`、`typedef`/`using`/`enum` 与对象式宏
- [ ] 方言剩余高级特性（Lambda、自定义比较器函数、完整指针算术、继承、异常、函数式宏、结构化绑定等）
- [x] `hywpy compile` 生成独立原生 `.exe` 或带便携 Python 运行时的 `.exe`
- [x] `hywpy run` 执行后自动清理 `.hywpycache/`（及旧名 `.hywcache/`）
- [x] PyInstaller 打包 `hywpy.exe`，内置完整 Python 标准库、Tcl/Tk、运行依赖与 g++ 工具链
- [ ] 更完整的 Python 风格转译子集
- [ ] 原生嵌入路径的 `[bridge]` GIL / 异常策略接入
- [ ] 更多发行方式
