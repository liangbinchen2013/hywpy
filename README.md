# hywpy

Python 增强版（hywpy）：在标准 Python 之上提供更顺手的工具与体验。

> 项目正在搭建中，功能规划见后续迭代。

## 环境要求

- Python 3.10+
- Git

## 快速开始

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

```bash
hywpy --version
hywpy info
```

## 开发

```bash
ruff check .
ruff format --check .
pytest
```
