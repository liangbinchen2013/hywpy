"""End-to-end tests for the extended C++ compatibility layer (file IO, sleep, STL, arrays...)."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hywpy.frontend import interpolate_module, parse, transpile_cpp_host
from hywpy.runtime import cin
from hywpy.runtime import io as runtime_io


def _run(
    source: str,
    *,
    stdin: str = "",
    filename: str = "probe.hywpy",
    argv: tuple[str, ...] = (),
):
    module = parse(source, host="cpp", filename=filename)
    generated = transpile_cpp_host(module, block_codes=interpolate_module(module))
    output = io.StringIO()
    old_stdin = sys.stdin
    old_stdout = sys.stdout
    old_argv = sys.argv
    sys.stdin = io.StringIO(stdin)
    sys.argv = ["main.py", *argv]
    cin.reset()
    try:
        with contextlib.redirect_stdout(output):
            exec(compile(generated.source, "<generated>", "exec"), {"__name__": "__main__"})
    finally:
        try:
            sys.stdout.flush()
        except (OSError, ValueError):
            pass
        sys.stdin = old_stdin
        sys.stdout = old_stdout
        sys.argv = old_argv
        cin.reset()
        runtime_io._hywpy_reset_ios_flags()
    return output.getvalue()


def _run_cli(cwd: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-m", "hywpy", *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=cwd,
        env=env,
    )


def test_file_stream_read_write_getline_and_extraction_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    output = _run(
        """
        std::ofstream fout("data.txt")
        fout << "3 4" << std::endl
        fout << "hello world" << std::endl
        fout.close()

        std::ifstream fin("data.txt")
        int a = 0
        int b = 0
        fin >> a >> b
        std::string line
        getline(fin, line)
        std::cout << a + b << " " << line << std::endl

        std::ifstream counter("data.txt")
        int total = 0
        int value = 0
        while (counter >> value) { total = total + value }
        std::cout << total << std::endl
        """
    )

    assert output == "7 hello world\n7\n"
    assert (tmp_path / "data.txt").read_text(encoding="utf-8") == "3 4\nhello world\n"


def test_ifstream_open_is_open_fail_and_eof(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "in.txt").write_text("10 20\n", encoding="utf-8")
    output = _run(
        """
        std::ifstream fin
        fin.open("in.txt")
        std::cout << fin.is_open() << std::endl
        int a = 0
        int b = 0
        fin >> a >> b
        std::cout << a + b << std::endl
        fin.close()
        std::cout << fin.is_open() << std::endl
        std::ifstream missing("does_not_exist_zz.txt")
        if (!missing) { std::cout << "missing" << std::endl }
        """
    )

    assert output == "1\n30\n0\nmissing\n"


def test_freopen_redirects_cin_and_cout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "in.txt").write_text("21\n", encoding="utf-8")
    output = _run(
        """
        freopen("in.txt", "r", stdin)
        freopen("out.txt", "w", stdout)
        int a = 0
        std::cin >> a
        std::cout << a * 2 << std::endl
        """
    )

    assert output == ""
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "42\n"


def test_cstdio_fopen_fscanf_fprintf_scanf_printf_sprintf_sscanf(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "c.txt").write_text("2 3\n", encoding="utf-8")
    output = _run(
        """
        #include <cstdio>
        FILE *fp = fopen("c.txt", "r")
        int a = 0
        int b = 0
        fscanf(fp, "%d%d", &a, &b)
        fclose(fp)
        FILE *out = fopen("out.txt", "w")
        fprintf(out, "sum=%d\\n", a + b)
        fclose(out)
        printf("printf=%d %d\\n", a, b)
        char buf[32]
        sprintf(buf, "%d-%s", 42, "x")
        std::cout << buf << std::endl
        int n = 0
        char word[20]
        sscanf("17 ok", "%d %s", &n, word)
        std::cout << n << " " << word << std::endl
        """
    )

    assert output == "printf=2 3\n42-x\n17 ok\n"
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "sum=5\n"


def test_scanf_reads_stdin_values() -> None:
    output = _run(
        """
        int n = 0
        int m = 0
        scanf("%d %d", &n, &m)
        printf("%d\\n", n * m)
        """,
        stdin="6 7\n",
    )

    assert output == "42\n"


def test_stringstream_and_iostream_manipulators() -> None:
    output = _run(
        """
        #include <sstream>
        std::stringstream ss
        ss << 12 << " " << 34
        int a = 0
        int b = 0
        ss >> a >> b
        std::cout << a + b << std::endl

        std::ostringstream oss
        oss << "x=" << 5
        std::string text = oss.str()
        std::cout << text << std::endl

        std::istringstream iss("8 9")
        iss >> a >> b
        std::cout << a * b << std::endl

        double pi = 3.1415926
        std::cout << std::fixed << std::setprecision(2) << pi << std::endl
        std::cout << std::setw(5) << 42 << std::endl
        std::cout << std::hex << 255 << std::dec << " " << 10 << std::endl
        """
    )

    # Stringstream starts at the beginning in this dialect (no seekg needed).
    assert "46\nx=5\n72\n3.14\n   42\nff 10\n" == output


def test_sleep_and_chrono_timing() -> None:
    start = time.perf_counter()
    output = _run(
        """
        #include <thread>
        #include <chrono>
        auto begin = std::chrono::steady_clock::now()
        Sleep(10)
        std::this_thread::sleep_for(std::chrono::milliseconds(5))
        std::this_thread::sleep_for(5ms)
        usleep(2000)
        auto finish = std::chrono::steady_clock::now()
        auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(finish - begin)
        std::cout << (elapsed.count() >= 15) << std::endl
        int c = clock()
        std::cout << (c >= 0) << " " << CLOCKS_PER_SEC << std::endl
        """
    )
    wall = time.perf_counter() - start

    assert output == "1\n1 1000\n"
    assert wall >= 0.015


def test_random_srand_rand_mt19937_uniform_distribution() -> None:
    output = _run(
        """
        #include <random>
        std::mt19937 rng(12345)
        std::uniform_int_distribution<int> dist(1, 10)
        int x = dist(rng)
        std::cout << (x >= 1 && x <= 10) << std::endl
        srand(1)
        int a = rand() % 100
        std::cout << (a >= 0 && a < 100) << " " << RAND_MAX << std::endl
        """
    )

    assert output == "1\n1 32767\n"


def test_queue_stack_priority_queue_deque_multiset_unordered_bitset() -> None:
    output = _run(
        """
        #include <queue>
        #include <stack>
        #include <deque>
        #include <set>
        #include <unordered_set>
        #include <unordered_map>
        #include <bitset>
        std::queue<int> q
        q.push(1)
        q.push(2)
        std::cout << q.front() << q.back() << q.size() << std::endl
        q.pop()
        std::cout << q.front() << q.empty() << std::endl

        std::stack<int> st
        st.push(3)
        st.push(5)
        std::cout << st.top() << st.size() << std::endl
        st.pop()
        std::cout << st.top() << st.empty() << std::endl

        std::priority_queue<int> pq
        pq.push(3)
        pq.push(9)
        pq.push(5)
        std::cout << pq.top() << std::endl
        pq.pop()
        std::cout << pq.top() << std::endl

        std::priority_queue<int, std::vector<int>, std::greater<int>> minq
        minq.push(3)
        minq.push(9)
        minq.push(5)
        std::cout << minq.top() << std::endl

        std::deque<int> dq
        dq.push_back(1)
        dq.push_front(0)
        dq.push_back(2)
        std::cout << dq.front() << dq.back() << dq.size() << std::endl

        std::multiset<int> ms
        ms.insert(3)
        ms.insert(1)
        ms.insert(3)
        std::cout << ms.count(3) << ms.size() << " "
        for (auto x : ms) { std::cout << x }
        std::cout << std::endl

        std::unordered_map<std::string, int> um
        um["x"] = 5
        um["y"] += 2
        std::cout << um["x"] + um["y"] + um["z"] << std::endl
        std::unordered_set<int> us
        us.insert(4)
        us.insert(4)
        us.insert(5)
        std::cout << us.size() << us.count(4) << std::endl

        std::bitset<8> bs
        bs.set(2)
        bs.set(5)
        std::cout << bs.count() << bs[2] << bs[0] << bs.to_string() << std::endl
        """
    )

    assert output == "122\n20\n52\n30\n9\n5\n3\n023\n23 133\n7\n21\n21000100100\n"


def test_priority_queue_custom_comparator() -> None:
    output = _run(
        """
        bool ascending(int a, int b) { return a > b; }
        std::priority_queue<int, std::vector<int>, decltype(ascending)> pq(ascending)
        pq.push(3)
        pq.push(1)
        pq.push(2)
        std::cout << pq.top() << " "
        while (!pq.empty()) {
            std::cout << pq.top()
            pq.pop()
        }
        std::cout << std::endl

        auto comp = [](int a, int b) { return a > b; }
        std::priority_queue<int, std::vector<int>, decltype(comp)> pq2(comp)
        pq2.push(5)
        pq2.push(2)
        pq2.push(8)
        pq2.push(1)
        std::cout << pq2.top() << " "
        while (!pq2.empty()) {
            std::cout << pq2.top()
            pq2.pop()
        }
        std::cout << std::endl

        std::priority_queue<int, std::vector<int>, greater<int>> pq3
        pq3.push(4)
        pq3.push(9)
        pq3.push(2)
        std::cout << pq3.top() << std::endl

        std::priority_queue<int> pq4 = {3, 1, 2}
        std::cout << pq4.top() << " "
        pq4.pop()
        std::cout << pq4.top() << std::endl

        using pii = std::pair<int, int>
        auto pair_cmp = [](const pii& a, const pii& b) {
            return a.second > b.second;
        }
        std::priority_queue<pii, std::vector<pii>, decltype(pair_cmp)> pq5(pair_cmp)
        pq5.push(std::make_pair(1, 5))
        pq5.push(std::make_pair(2, 2))
        pq5.push(std::make_pair(3, 9))
        std::cout << pq5.top().second << " " << pq5.top().first << std::endl
        """
    )

    assert output == "1 123\n1 1258\n2\n3 2\n2 2\n"


def test_pair_vector_sort_and_algorithms() -> None:
    output = _run(
        """
        #include <vector>
        #include <algorithm>
        #include <numeric>
        std::pair<int, std::string> p = {2, "b"}
        std::cout << p.first << p.second << std::endl
        std::vector<std::pair<int, int>> pairs = {{3, 1}, {1, 2}, {2, 0}}
        std::sort(pairs.begin(), pairs.end())
        std::cout << pairs[0].first << pairs[1].first << pairs[2].first << std::endl

        std::vector<int> v = {5, 1, 3, 1, 2}
        std::sort(v.begin(), v.end())
        std::reverse(v.begin(), v.end())
        std::cout << v[0] << v[4] << std::endl
        std::vector<int> sorted = {1, 2, 2, 3, 5}
        std::cout << (std::lower_bound(sorted.begin(), sorted.end(), 3) - sorted.begin()) << " "
        std::cout << (std::upper_bound(sorted.begin(), sorted.end(), 3) - sorted.begin()) << " "
        std::cout << std::accumulate(sorted.begin(), sorted.end(), 0) << std::endl
        std::fill(sorted.begin(), sorted.end(), 4)
        std::cout << sorted[0] << sorted[4] << std::endl
        std::cout << std::count(sorted.begin(), sorted.end(), 4) << std::endl
        std::vector<int> unique_v = {1, 2, 2, 3, 3, 3}
        int n = std::unique(unique_v.begin(), unique_v.end()) - unique_v.begin()
        std::cout << n << " " << unique_v[0] << unique_v[1] << unique_v[2] << std::endl
        std::vector<int> perm = {1, 2, 3}
        next_permutation(perm.begin(), perm.end())
        std::cout << perm[0] << perm[1] << perm[2] << std::endl
        std::vector<int> seq(5)
        std::iota(seq.begin(), seq.end(), 1)
        std::cout << seq[0] << seq[4] << std::endl
        std::cout << std::gcd(12, 18) << " " << std::lcm(4, 6) << std::endl
        """
    )

    assert output == "2b\n123\n51\n3 4 13\n44\n5\n3 123\n132\n15\n6 12\n"


def test_string_cmath_cctype_and_cstring_helpers() -> None:
    output = _run(
        """
        #include <string>
        #include <cmath>
        #include <cstring>
        #include <cctype>
        std::string s = "hello"
        s.append(" world")
        s.insert(5, ",")
        std::cout << s << " " << s.size() << " " << s.substr(0, 5) << " "
        std::cout << s.find("world") << " " << s.empty() << std::endl
        s.erase(5, 1)
        std::cout << s << " " << (s + "!") << std::endl
        std::cout << std::sqrt(16.0) << " " << std::pow(2, 10) << " "
        std::cout << std::fabs(-3.5) << " " << std::floor(2.9) << " "
        std::cout << std::ceil(2.1) << " " << std::max(3, 7) << " " << std::min(3, 7) << std::endl
        std::cout << strlen("abc") << " " << strcmp("a", "b") << " "
        std::cout << (isdigit('7') != 0) << " " << tolower('A') << " " << toupper('b') << std::endl
        std::cout << atoi("42") << " " << stoi("17") << " " << stod("2.5") << std::endl
        """
    )

    assert output == (
        "hello, world 12 hello 7 0\nhello world hello world!\n"
        "4 1024 3.5 2 3 7 3\n3 -1 1 a B\n42 17 2.5\n"
    )


def test_setfill_and_boolalpha_manipulators() -> None:
    output = _run(
        """
        std::cout << std::setfill('*') << std::setw(5) << 42 << "|"
        std::cout << std::setw(3) << 7 << std::endl
        std::cout << true << " " << false << " "
        std::cout << std::boolalpha << true << " " << false << " "
        std::cout << std::noboolalpha << true << " " << false << std::endl
        std::cout << std::setfill('0') << std::setw(4) << 9 << std::setfill(' ') << std::endl
        """
    )

    assert output == "***42|**7\n1 0 true false 1 0\n0009\n"


def test_string_view_helpers() -> None:
    output = _run(
        """
        std::string base = "hello world"
        std::string_view sv = base
        std::string_view literal = "abcdef"
        std::string_view copied = std::string_view("xyz")
        std::cout << sv.size() << " " << sv.substr(6) << " " << sv.find("world") << std::endl
        std::cout << sv.starts_with("he") << " " << sv.ends_with("ld") << " "
        std::cout << literal.starts_with("ab") << " " << literal.ends_with("ef") << std::endl
        sv.remove_prefix(6)
        std::cout << sv << " " << sv.size() << std::endl
        sv.remove_suffix(2)
        std::cout << sv << " " << sv.size() << " " << copied << " " << copied.size() << std::endl
        """
    )

    assert output == "11 world 6\n1 1 1 1\nworld 5\nwor 3 xyz 3\n"


def test_stringstream_clear_seekg_tellg() -> None:
    output = _run(
        """
        std::stringstream ss("10 20 30")
        int a = 0, b = 0, value = 0
        ss >> a >> b
        std::cout << a << " " << b << " " << ss.good() << " " << ss.eof() << std::endl
        int count = 0
        while (ss >> value) { count += 1 }
        std::cout << count << " " << ss.eof() << " " << ss.fail() << " " << ss.good() << std::endl
        ss.clear()
        std::cout << ss.good() << " " << ss.eof() << " " << ss.fail() << " " << std::endl
        ss.seekg(0)
        int x = 0
        ss >> x
        std::cout << x << " " << ss.tellg() << std::endl
        ss.str("40 50")
        ss.clear()
        int p = 0, q = 0
        ss >> p >> q
        std::cout << p << " " << q << " " << ss.tellg() << std::endl
        std::istringstream iss("7 8")
        int r = 0
        iss >> r
        std::ostringstream oss
        oss << "ok " << r
        std::cout << oss.str() << std::endl
        """
    )

    assert output == ("10 20 1 0\n1 1 1 0\n1 0 0 \n10 8\n40 50 5\nok 7\n")


def test_vector_emplace_back() -> None:
    output = _run(
        """
        std::vector<int> v
        v.emplace_back(3)
        v.emplace_back(1)
        v.emplace_back(2)
        std::sort(v.begin(), v.end())
        for (auto x : v) std::cout << x
        std::cout << std::endl
        std::vector<std::pair<int, std::string>> vp
        vp.emplace_back(1, "a")
        vp.emplace_back(2, "b")
        vp.emplace(vp.begin(), 0, "z")
        for (auto &p : vp) std::cout << p.first << p.second << " "
        std::cout << std::endl
        std::cout << (vp[0].first == 0) << std::endl
        """
    )

    assert output == "123\n0z 1a 2b \n1\n"


def test_binary_fread_fwrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    output = _run(
        """
        FILE *fp = fopen("binary.bin", "wb")
        std::vector<int> values = {1, -2, 300}
        std::vector<double> doubles = {1.5, -2.25}
        int w1 = fwrite(values, sizeof(values[0]), 3, fp)
        int w2 = fwrite(doubles, sizeof(double), 2, fp)
        fclose(fp)
        std::cout << w1 << " " << w2 << std::endl

        FILE *reader = fopen("binary.bin", "rb")
        std::vector<int> out(3)
        int n1 = fread(out, sizeof(int), 3, reader)
        std::cout << n1 << " " << out[0] << " " << out[1] << " " << out[2] << std::endl
        std::vector<double> dout = {0.0, 0.0}
        int n2 = fread(dout, sizeof(double), 2, reader)
        std::cout << n2 << " " << dout[0] << " " << dout[1] << std::endl
        std::cout << fread(out, sizeof(int), 1, reader) << std::endl
        fclose(reader)
        """
    )

    assert output == "3 2\n3 1 -2 300\n2 1.5 -2.25\n0\n"
    assert len((tmp_path / "binary.bin").read_bytes()) == 28


def test_ios_open_mode_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    output = _run(
        """
        std::ofstream trunc("flags.txt", std::ios::out | std::ios::trunc)
        trunc << "first" << std::endl
        trunc.close()
        std::ofstream app("flags.txt", std::ios::out | std::ios::app)
        app << "second" << std::endl
        app.close()
        std::ifstream reader("flags.txt")
        std::string line1 = ""
        std::string line2 = ""
        reader >> line1 >> line2
        std::fstream combo("combo.txt", std::ios::in | std::ios::out | std::ios::trunc)
        combo << "combined" << std::endl
        combo.close()
        std::ifstream combo_reader("combo.txt")
        std::string combined = ""
        combo_reader >> combined
        std::vector<int> nums = {7, 8}
        std::ofstream bout("flags.bin", std::ios::out | std::ios::binary | std::ios::trunc)
        int written = fwrite(nums, sizeof(int), 2, bout)
        bout.close()
        std::ifstream bin("flags.bin", std::ios::in | std::ios::binary)
        std::vector<int> back(2)
        int got = fread(back, sizeof(int), 2, bin)
        bin.close()
        std::cout << line1 << " " << line2 << " " << combined << " "
        std::cout << written << " " << got << " " << back[0] << " " << back[1] << std::endl
        """
    )

    assert output == "first second combined 2 2 7 8\n"
    assert (tmp_path / "flags.txt").read_text(encoding="utf-8").splitlines() == ["first", "second"]
    assert (tmp_path / "flags.bin").read_bytes() == b"\x07\x00\x00\x00\x08\x00\x00\x00"


def test_std_array_fixed_semantics() -> None:
    output = _run(
        """
        std::array<int, 3> a
        a.fill(7)
        std::cout << a.size() << " " << a[0] << a[1] << a[2] << std::endl
        std::array<int, 3> b = {1, 2, 3}
        std::cout << b.size() << " " << b[0] << b[1] << b[2] << std::endl
        std::array<int, 4> c = {5}
        std::cout << c.size() << " " << c[0] << c[1] << c[2] << c[3] << std::endl
        std::array<int, 2> d = {9, 8, 7}
        std::cout << d.size() << " " << d[0] << d[1] << std::endl
        """
    )

    assert output == "3 777\n3 123\n4 5000\n2 98\n"


def test_chrono_duration_arithmetic() -> None:
    output = _run(
        """
        auto a = std::chrono::milliseconds(1500)
        auto b = std::chrono::seconds(2)
        auto c = std::chrono::milliseconds(500)
        auto sum = a + c
        auto diff = b - a
        auto scaled = c * 3
        auto divided = scaled / 3
        std::cout << sum.count() << " " << diff.count() << " "
        std::cout << scaled.count() << " " << divided.count() << std::endl
        auto parts = std::chrono::duration_cast<std::chrono::seconds>(a)
        std::cout << parts.count() << " " << (a < b) << " "
        std::cout << (a == std::chrono::milliseconds(1500)) << " " << (b - a > c) << std::endl
        std::cout << (b / c) << " " << (-c).count() << std::endl
        auto start = std::chrono::steady_clock::now()
        auto end = start + c
        auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(end - start)
        std::cout << elapsed.count() << " " << (end > start) << std::endl
        """
    )

    assert output == "2000 500 1500 500\n1 1 1 0\n4 -500\n500 1\n"


def test_static_class_members_and_methods() -> None:
    output = _run(
        """
        class Counter {
        public:
            static int count;
            static const int BASE = 10;
            int id;
            Counter(int v) : id(v) {
                count++;
            }
            static int get() {
                return count;
            }
            static int add(int a, int b) {
                return a + b;
            }
            int next() {
                return add(id, 1);
            }
        };
        int Counter::count = 0;

        Counter c1(1)
        Counter c2(2)
        std::cout << Counter::count << " " << Counter::get() << " "
        std::cout << c1.next() << " " << Counter::add(2, 3) << std::endl
        std::cout << Counter::BASE << " " << Counter::count + Counter::BASE << std::endl
        Counter::count = 5
        Counter c3(3)
        std::cout << Counter::count << " " << Counter::get() << std::endl
        """
    )

    assert output == "2 2 2 5\n10 12\n6 6\n"


def test_class_operator_overloads() -> None:
    output = _run(
        """
        class Point {
        public:
            int x;
            int y;
            Point(int a = 0, int b = 0) : x(a), y(b) {}
            Point operator+(const Point& other) const {
                return Point(x + other.x, y + other.y);
            }
            bool operator<(const Point& other) const {
                return x * 10 + y < other.x * 10 + other.y;
            }
            bool operator==(const Point& other) const {
                return x == other.x && y == other.y;
            }
            int operator[](int index) const {
                return index == 0 ? x : y;
            }
            int operator()(int k) const {
                return x * k + y;
            }
        };

        std::vector<Point> points = {Point(3, 1), Point(2, 0), Point(1, 2)};
        std::sort(points.begin(), points.end());
        for (auto& p : points) { std::cout << p.x << p.y << " " }
        std::cout << std::endl
        Point a(1, 2);
        Point b(3, 1);
        Point c = a + b;
        std::cout << c.x << " " << c.y << " "
        std::cout << (a < b) << " " << (a == b) << " " << (a == Point(1, 2)) << std::endl
        std::cout << a[0] << " " << a[1] << " " << a(3) << std::endl
        """
    )

    assert output == "12 20 31 \n4 3 1 0 1\n1 2 5\n"


def test_std_function_and_lambda_helpers() -> None:
    output = _run(
        """
        int twice(int x) { return x * 2; }
        int apply(std::function<int(int)> f, int x) { return f(x); }
        std::function<int(int)> choose(bool flag) {
            std::function<int(int)> inc = [](int x) { return x + 1; };
            if (flag) { return inc; }
            return twice;
        }
        std::function<int(int)> inc = [](int x) { return x + 1; };
        std::function<int(int)> dbl = twice;
        std::function<int(int)> op = inc;
        op = dbl;
        std::function<int(int, int)> add = [](int a, int b) { return a + b; };
        int base = 3;
        std::function<int(int)> addbase = [base](int x) { return x + base; };
        std::cout << apply(inc, 4) << " " << op(5) << " " << add(2, 3) << " "
        std::cout << choose(true)(10) << " " << choose(false)(10) << " " << addbase(7) << std::endl;
        """
    )

    assert output == "5 10 5 11 20 10\n"


def test_container_iterator_loop() -> None:
    output = _run(
        """
        std::vector<int> v = {10, 20, 30}
        std::vector<int>::iterator it = v.begin()
        int sum = 0
        while (it != v.end()) {
            sum += *it
            ++it
        }
        std::cout << sum << " " << v.size() << std::endl
        auto it2 = v.begin()
        *it2 = 99
        ++it2
        std::cout << v[0] << " " << *it2 << std::endl
        std::vector<std::pair<int, int>> pairs = {{1, 2}, {3, 4}}
        for (auto pit = pairs.begin(); pit != pairs.end(); ++pit) {
            std::cout << pit->first << ":" << pit->second << " "
        }
        std::cout << std::endl
        """
    )

    assert output == "60 3\n99 20\n1:2 3:4 \n"


def test_multistatement_lambdas() -> None:
    output = _run(
        """
        std::function<int(int)> sum_to = [](int n) {
            int total = 0
            for (int i = 1; i <= n; ++i) {
                total += i
            }
            return total
        }
        std::cout << sum_to(5) << std::endl

        int factor = 3
        auto transform = [&](int x) {
            int y = x * factor
            if (y % 2 == 0) {
                return y + 1
            }
            return y - 2
        }
        std::cout << transform(6) << " " << transform(3) << std::endl

        std::vector<int> v = {5, 1, 4, 2, 3}
        std::sort(v.begin(), v.end(), [](int a, int b) {
            int pa = a % 2
            int pb = b % 2
            if (pa != pb) {
                return pa > pb
            }
            return a < b
        })
        for (auto x : v) { std::cout << x }
        std::cout << std::endl

        int base = 10
        auto make_adder = [&](int add) {
            return [&](int x) {
                int result = base + add + x
                return result
            }
        }
        auto adder = make_adder(5)
        std::cout << adder(15) << std::endl
        """
    )

    assert output == "15\n19 7\n13524\n30\n"


def test_multi_variable_c_style_for_loops() -> None:
    output = _run(
        """
        int total = 0
        for (int i = 1, j = 0; i < 4; ++i) {
            j += i
            total += j
        }
        std::cout << total << std::endl
        int steps = 0
        for (int i = 0, j = 3; i < j; i++, j--) {
            steps++
        }
        std::cout << steps << std::endl
        """
    )

    assert output == "10\n2\n"


def test_cstring_strstr_chr_tok() -> None:
    output = _run(
        """
        std::string s = "hello world"
        std::cout << (strstr(s.c_str(), "world") != NULL) << " "
        std::cout << strstr(s.c_str(), "world") << " "
        std::cout << (strstr(s.c_str(), "zzz") == NULL) << std::endl
        std::cout << strchr(s.c_str(), 'o') << " " << strrchr(s.c_str(), 'o') << " "
        std::cout << (strchr(s.c_str(), 'z') == NULL) << std::endl

        std::string buf = "a,bb,ccc"
        auto tok = strtok(buf, ",")
        while (tok != NULL) {
            std::cout << tok << "|"
            tok = strtok(NULL, ",")
        }
        std::cout << std::endl
        std::cout << (strcmp(strchr(s.c_str(), 'w'), "world") == 0) << std::endl
        """
    )

    assert output == "1 world 1\no world orld 1\na|bb|ccc|\n1\n"


def test_arrays_pointers_references_new_delete() -> None:
    output = _run(
        """
        int a[5]
        for (int i = 0; i < 5; i++) { a[i] = i * i }
        std::cout << a[0] << a[4] << std::endl
        int b[3] = {7, 8, 9}
        std::cout << b[0] + b[1] + b[2] << std::endl
        int m[2][3] = {{1, 2, 3}, {4, 5, 6}}
        std::cout << m[1][2] << m[0][1] << std::endl
        int c[] = {4, 5}
        std::cout << c[1] << std::endl

        int x = 5
        int *p = &x
        *p = 7
        std::cout << x << " " << *p << std::endl
        (*p)++
        std::cout << x << std::endl
        int &r = x
        r = 9
        std::cout << x << " " << r << std::endl
        int *q = new int(3)
        *q = *q + 4
        std::cout << *q << std::endl
        delete q
        """
    )

    assert output == "016\n24\n62\n5\n7 7\n8\n9 9\n7\n"


def test_switch_do_while_and_macros() -> None:
    output = _run(
        """
        #define MOD 1000000007
        #define LIMIT 5
        #define EXTRA LIMIT + 2
        std::cout << MOD << " " << LIMIT << " " << EXTRA << std::endl
        int n = 3
        for (int i = 0; i < n; i++) {
            switch (i) {
                case 0: std::cout << "zero "; break
                case 1: std::cout << "one "; break
                default: std::cout << "other "
            }
        }
        std::cout << std::endl
        int x = 0
        int sum = 0
        do { sum = sum + x; x++ } while (x < 3)
        std::cout << sum << " " << x << std::endl
        std::cout << INT_MAX << " " << EOF << std::endl
        """
    )

    assert output == "1000000007 5 7\nzero one other \n3 3\n2147483647 -1\n"


def test_function_like_macros() -> None:
    output = _run(
        """
        #define rep(i, a, b) for (int i = (a); i < (b); ++i)
        #define all(x) x.begin(), x.end()
        #define sq(x) ((x) * (x))
        #define MAX2(a, b) ((a) > (b) ? (a) : (b))
        #define add(a, b) ((a) + (b))
        #define TWICE(x) add(x, x)

        std::vector<int> v = {3, 1, 2}
        std::sort(all(v))
        rep(i, 0, (int)v.size()) {
            std::cout << v[i] << " "
        }
        std::cout << std::endl
        std::cout << sq(MAX2(1, 3)) << " "
        std::cout << add(std::max(1, 2), 3) << " "
        std::cout << TWICE(sq(2)) << std::endl
        """
    )

    assert output == "1 2 3 \n9 5 8\n"


def test_typedef_using_enum_sort_comparator_and_unique_erase() -> None:
    output = _run(
        """
        typedef long long ll
        using pii = std::pair<int, int>
        enum Color { RED, GREEN = 5, BLUE }
        ll big = 100
        pii p = {3, 4}
        Color c = Color::GREEN
        std::cout << big << " " << p.first + p.second << " "
        std::cout << RED << " " << GREEN << " " << BLUE << " " << c << std::endl

        std::vector<int> v = {1, 2, 2, 3, 3, 3}
        v.erase(std::unique(v.begin(), v.end()), v.end())
        std::cout << v.size() << " "
        for (auto x : v) { std::cout << x }
        std::cout << std::endl

        std::vector<int> nums = {3, 1, 2}
        std::sort(nums.begin(), nums.end(), std::greater<int>())
        std::cout << nums[0] << nums[1] << nums[2] << std::endl
        std::sort(nums.begin(), nums.end(), std::less<int>())
        std::cout << nums[0] << nums[1] << nums[2] << std::endl
        """
    )

    assert output == "100 7 0 5 6 5\n3 123\n321\n123\n"


def test_lambda_expressions_and_custom_sort_comparators() -> None:
    output = _run(
        """
        bool descending(int a, int b) { return a > b; }

        int main() {
            std::vector<int> v = {3, 1, 4, 1, 5};
            std::sort(v.begin(), v.end(), descending);
            for (auto x : v) std::cout << x;
            std::cout << std::endl;

            std::sort(v.begin(), v.end(), [](int a, int b) { return a < b; });
            for (auto x : v) std::cout << x;
            std::cout << std::endl;

            auto descending_lambda = [&](const int &a, const int &b) { return a > b; };
            std::sort(v.begin(), v.end(), descending_lambda);
            for (auto x : v) std::cout << x;
            std::cout << std::endl;

            auto ascending_generic = [](const auto &a, const auto &b) -> bool {
                return a < b;
            };
            std::sort(v.begin(), v.end(), ascending_generic);
            for (auto x : v) std::cout << x;
            std::cout << std::endl;

            int gap = 10;
            std::vector<int> custom = {1, 4, 2, 3};
            std::sort(custom.begin(), custom.end(), [gap](int a, int b) {
                return (a - gap) * (a - gap) < (b - gap) * (b - gap);
            });
            for (auto x : custom) std::cout << x;
            std::cout << std::endl;

            std::vector<std::pair<int, int>> pairs = {{1, 3}, {2, 1}, {3, 2}};
            std::sort(
                pairs.begin(),
                pairs.end(),
                [](const std::pair<int, int> &a, const std::pair<int, int> &b) {
                    return a.second < b.second;
                }
            );
            for (auto &p : pairs) std::cout << p.second;
            std::cout << std::endl;

            auto constant = [](int) { return 7; };
            auto factorial = [&](auto &&self, int n) -> int {
                return n <= 1 ? 1 : n * self(self, n - 1);
            };
            int answer = [](int x) { return x * 2; }(21);
            std::cout << constant(1) << " " << factorial(factorial, 5) << " ";
            std::cout << answer << std::endl;
            return 0;
        }
        """
    )

    assert output == ("54311\n11345\n54311\n11345\n4321\n123\n7 120 42\n")


def test_tuple_structured_bindings_and_tie() -> None:
    output = _run(
        """
        std::tuple<int, std::string, int> t = {1, "hi", 3}
        std::cout << std::get<0>(t) << " " << std::get<1>(t) << " "
        std::cout << std::get<2>(t) << std::endl
        auto t2 = std::make_tuple(4, 5, 6)
        auto [a, b, c] = t2
        std::cout << a + b + c << std::endl
        int x = 0
        int y = 0
        std::tie(x, y) = std::make_tuple(8, 9)
        std::cout << x << y << std::endl
        std::vector<std::pair<int, int>> vp = {{1, 2}, {3, 4}}
        for (auto& [p, q] : vp) {
            std::cout << p + q << " "
        }
        std::cout << std::endl
        std::map<std::string, int> mp
        mp["b"] = 2
        mp["a"] = 1
        for (auto& [k, v] : mp) {
            std::cout << k << v << " "
            v += 10
        }
        std::cout << std::endl << mp["a"] << mp["b"] << std::endl
        """
    )

    assert output == "1 hi 3\n15\n89\n3 7 \na1 b2 \n1112\n"


def test_map_iterators_and_mutable_entries() -> None:
    output = _run(
        """
        std::map<int, int> mp
        mp[3] = 30
        mp[1] = 10
        mp[2] = 20
        for (std::map<int, int>::iterator it = mp.begin(); it != mp.end(); ++it) {
            std::cout << it->first << ":" << it->second << " "
        }
        std::cout << std::endl
        auto it = mp.find(2)
        if (it != mp.end()) {
            it->second += 5
            std::cout << (*it).first << " " << (*it).second << std::endl
        }
        auto missing = mp.find(9)
        std::cout << (missing == mp.end()) << std::endl
        mp.erase(mp.find(1))
        for (auto& [k, v] : mp) std::cout << k << v << " "
        std::cout << std::endl
        std::unordered_map<int, int> um
        um[2] = 22
        um[1] = 11
        auto uit = um.begin()
        std::cout << uit->first << " " << uit->second << std::endl
        auto found = um.find(1)
        std::cout << found->first << " " << found->second << std::endl
        """
    )

    assert output == "1:10 2:20 3:30 \n2 25\n1\n225 330 \n2 22\n1 11\n"


def test_multimap_and_unordered_multiset() -> None:
    output = _run(
        """
        std::multimap<int, std::string> mm = {{2, "b"}, {1, "a"}, {2, "bb"}, {3, "c"}}
        std::cout << mm.size() << " " << mm.count(2) << std::endl
        for (auto it = mm.begin(); it != mm.end(); ++it) {
            std::cout << it->first << ":" << it->second << " "
        }
        std::cout << std::endl
        for (auto& [k, v] : mm) std::cout << k << v << " "
        std::cout << std::endl
        auto found = mm.find(2)
        found->second = "B"
        std::cout << found->first << "=" << found->second << " "
        std::cout << (mm.find(9) == mm.end()) << std::endl
        for (auto it = mm.lower_bound(2); it != mm.upper_bound(2); ++it) {
            std::cout << it->first << it->second << " "
        }
        std::cout << std::endl
        auto range = mm.equal_range(2)
        std::cout << range.first->first << " " << range.second->first << std::endl
        std::cout << mm.erase(2) << " " << mm.size() << " " << mm.count(2) << std::endl
        for (auto it = mm.begin(); it != mm.end(); ++it) std::cout << it->first << it->second << " "
        std::cout << std::endl
        mm.erase(mm.begin())
        for (auto it = mm.begin(); it != mm.end(); ++it) std::cout << it->first << it->second << " "
        std::cout << std::endl

        std::unordered_multiset<int> us = {3, 1, 3, 2, 3}
        std::cout << us.size() << " " << us.count(3) << " "
        for (auto x : us) { std::cout << x }
        std::cout << std::endl
        us.erase(3)
        std::cout << us.count(3) << " " << us.size() << " "
        us.insert(7)
        us.insert(1)
        for (auto x : us) { std::cout << x }
        std::cout << std::endl
        """
    )

    assert output == (
        "4 2\n1:a 2:b 2:bb 3:c \n1a 2b 2bb 3c \n2=B 1\n2B 2bb \n"
        "2 3\n2 2 0\n1a 3c \n3c \n5 3 31323\n0 2 1271\n"
    )


def test_extended_stl_algorithms_and_comparators() -> None:
    output = _run(
        """
        int main() {
            std::vector<int> data = {5, 1, 4, 2, 3};
            std::cout << *std::max_element(data.begin(), data.end()) << " ";
            std::cout << *std::min_element(data.begin(), data.end()) << " ";
            std::cout << (std::max_element(data.begin(), data.end()) - data.begin());
            std::cout << std::endl;

            auto desc = [](int x, int y) { return x > y; };
            std::cout << *std::max_element(data.begin(), data.end(), desc) << " ";
            std::cout << *std::min_element(data.begin(), data.end(), desc);
            std::cout << std::endl;

            std::rotate(data.begin(), data.begin() + 2, data.end());
            for (auto x : data) std::cout << x;
            std::cout << std::endl;

            std::nth_element(data.begin(), data.begin() + 2, data.end());
            std::cout << data[2] << std::endl;

            std::partial_sort(data.begin(), data.begin() + 3, data.end());
            for (int i = 0; i < 3; ++i) std::cout << data[i];
            std::cout << std::endl;

            std::vector<int> left = {1, 3, 5};
            std::vector<int> right = {2, 4, 6};
            std::vector<int> merged;
            std::merge(
                left.begin(), left.end(),
                right.begin(), right.end(),
                std::back_inserter(merged)
            );
            for (auto x : merged) std::cout << x;
            std::cout << std::endl;

            std::vector<int> reverse_merged;
            std::merge(
                left.begin(), left.end(),
                right.begin(), right.end(),
                std::back_insert_iterator<std::vector<int>>(reverse_merged),
                [](int a, int b) { return a > b; }
            );
            for (auto x : reverse_merged) std::cout << x;
            std::cout << std::endl;

            std::vector<int> halves = {2, 4, 1, 3};
            std::inplace_merge(halves.begin(), halves.begin() + 2, halves.end());
            for (auto x : halves) std::cout << x;
            std::cout << std::endl;
            return 0;
        }
        """
    )

    assert output == "5 1 0\n1 5\n42351\n3\n123\n123456\n654321\n1234\n"


def test_conditional_compilation_if_directives() -> None:
    output = _run(
        """
        #define FLAG 1
        #define LEVEL 3
        #ifdef FLAG
        int a = 1
        #else
        int a = 2
        #endif
        #if LEVEL >= 2 && defined(FLAG)
        int b = 10
        #elif LEVEL == 1
        int b = 20
        #else
        int b = 30
        #endif
        #if 0
        std::string bad = "inactive"
        #if 1
        this line should be skipped
        #endif
        #endif
        #ifndef MISSING
        int c = 3
        #else
        int c = 4
        #endif
        #if defined LEVEL && !defined(MISSING)
        int e = 7
        #else
        int e = 8
        #endif
        #undef FLAG
        #ifdef FLAG
        int d = 5
        #else
        int d = 6
        #endif
        #if 1
        #if 1
        int f = 9
        #else
        int f = 10
        #endif
        #else
        int f = 11
        #endif
        std::cout << a << " " << b << " " << c << " " << d << " "
        std::cout << e << " " << f << std::endl
        """
    )

    assert output == "1 10 3 6 7 9\n"


def test_try_catch_throw_exceptions() -> None:
    output = _run(
        """
        try {
            throw 5
        } catch (int e) {
            std::cout << "caught " << e << std::endl
        }

        try {
            throw std::runtime_error("boom")
        } catch (const std::exception &e) {
            std::cout << "error " << e.what() << std::endl
        }

        try {
            throw std::string("hello")
        } catch (const char* msg) {
            std::cout << "string " << msg << std::endl
        }

        try {
            try {
                throw 1
            } catch (string s) {
                std::cout << "wrong" << std::endl
            } catch (...) {
                std::cout << "inner" << std::endl
                throw std::runtime_error("outer boom")
            }
        } catch (const std::exception &e) {
            std::cout << e.what() << std::endl
        }

        try {
            throw 42
        } catch (const char* s) {
            std::cout << "not string" << std::endl
        } catch (int code) {
            std::cout << "code " << code << std::endl
        }

        try {
            throw std::runtime_error("x")
        } catch (...) {
            std::cout << "all" << std::endl
        }
        """
    )

    assert output == ("caught 5\nerror boom\nstring hello\ninner\nouter boom\ncode 42\nall\n")


def test_unpinned_headerless_file_io_and_sleep_script_cli(
    tmp_path: Path,
    pytestconfig: pytest.Config,
) -> None:
    del pytestconfig
    source = tmp_path / "io_sleep.hywpy"
    source.write_text(
        'std::ofstream fout("out.txt")\n'
        'fout << "value=" << 42 << std::endl\n'
        "fout.close()\n"
        "Sleep(5)\n"
        'std::ifstream fin("out.txt")\n'
        "std::string line\n"
        "getline(fin, line)\n"
        "std::cout << line << std::endl\n",
        encoding="utf-8",
    )

    checked = _run_cli(tmp_path, "check", str(source))
    assert checked.returncode == 0, checked.stderr
    assert "C++ 已转译为" in checked.stdout

    ran = _run_cli(tmp_path, "run", str(source))
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == "value=42\n"
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "value=42\n"
    assert not (tmp_path / ".hywpycache").exists()


def test_runtime_stream_and_container_classes_directly() -> None:
    from hywpy.runtime import (
        _CppBitset,
        _CppDeque,
        _CppMultiSet,
        _CppPair,
        _CppPriorityQueue,
        _CppQueue,
        _CppStack,
        _CppString,
        _hywpy_array,
        _hywpy_ifstream,
        _hywpy_ofstream,
        _hywpy_stringstream,
    )

    assert _CppPair(1, 2) < _CppPair(2, 0)
    assert _CppString("ab").append("c") == "abc"
    queue = _CppQueue([1, 2])
    queue.push(3)
    assert queue.front() == 1 and queue.back() == 3 and queue.size() == 3
    stack = _CppStack([1])
    stack.push(4)
    assert stack.top() == 4 and stack.size() == 2
    pq = _CppPriorityQueue([3, 9, 5])
    assert pq.top() == 9
    minq = _CppPriorityQueue([3, 9, 5], min_heap=True)
    assert minq.top() == 3
    dq = _CppDeque([1])
    dq.push_front(0)
    assert list(dq) == [0, 1]
    ms = _CppMultiSet([3, 1, 3])
    assert list(ms) == [1, 3, 3] and ms.count(3) == 2
    bits = _CppBitset(8, 0)
    bits.set(2)
    assert bits.to_string() == "00000100" and bits.count() == 1
    array = _hywpy_array([2, 2], [[1, 2], [3, 4]])
    assert array[1][0] == 3
    assert sorted([3, 1, 2], key=runtime_io._hywpy_cmp_to_key(None)) == [1, 2, 3]
    assert sorted(
        [3, 1, 2],
        key=runtime_io._hywpy_cmp_to_key(lambda left, right: left > right),
    ) == [3, 2, 1]
    assert sorted(
        [2, 1, 2],
        key=runtime_io._hywpy_cmp_to_key(lambda left, right: left < right),
    ) == [1, 2, 2]
    stream = _hywpy_stringstream()
    stream << 5 << " " << 6
    assert stream.read_int() == 5 and stream.read_int() == 6

    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "sample.txt"
        writer = _hywpy_ofstream(target)
        writer << "hello" << runtime_io._to_str(123)
        writer.close()
        reader = _hywpy_ifstream(target)
        assert reader.getline() == "hello123"
        reader.close()
