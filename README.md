# Photo Metadata Console

只读扫描本地照片的 EXIF / 元数据，汇总统计并在 Web 页面展示。不修改原始照片文件。

## 功能

- 递归扫描 JPEG、RAW 等常见格式（CR2、NEF、ARW、DNG 等）
- 提取焦段、ISO、光圈、快门、拍摄模式（P/A/S/M）、机身/镜头等信息
- 结果缓存到本地 SQLite，支持增量扫描（按文件修改时间跳过未变更文件）
- 两个 Web 页面：
  - **数据表** `/` — 扫描、列表、数字统计
  - **图表分析** `/charts` — 焦段/ISO/光圈/快门分布、热力图、曝光散点图等

> 焦段优先使用 EXIF 中的全画幅等效焦距（`FocalLengthIn35mmFilm`）。

## 环境要求

- Python 3.9+
- 依赖见 `requirements.txt`

## 安装

```bash
cd photo
python -m venv .venv

# Windows
.venv\Scripts\activate

pip install -r requirements.txt
```

若 pip 镜像异常，可改用官方源：

```bash
pip install -r requirements.txt -i https://pypi.org/simple
```

## 配置

编辑 `config.json`：

```json
{
  "photo_roots": ["D:/Photos"],
  "cache_db": "data/metadata.db",
  "web_host": "127.0.0.1",
  "web_port": 8765
}
```

| 字段 | 说明 |
|------|------|
| `photo_roots` | 照片目录，可填多个 |
| `cache_db` | 元数据缓存数据库路径 |
| `extensions` | 要扫描的文件扩展名 |
| `web_port` | Web 服务端口 |

## 运行

**PyCharm / 直接运行**（无参数时默认扫描并启动 Web）：

```bash
python main.py
```

**命令行参数**：

```bash
python main.py --scan          # 仅扫描
python main.py --serve         # 仅启动 Web
python main.py --stats         # 输出 JSON 统计
python main.py --path "D:/Photos" --scan --serve
```

浏览器访问：

- 数据表：http://127.0.0.1:8765/
- 图表分析：http://127.0.0.1:8765/charts

## 项目结构

```
photo/
├── main.py              # 入口
├── metadata_scanner.py  # 只读 EXIF 扫描
├── aggregator.py        # 统计聚合
├── web_app.py           # Flask Web 服务
├── config.json          # 配置
├── requirements.txt
├── templates/           # 页面模板
│   ├── index.html
│   └── charts.html
└── data/                # SQLite 缓存（自动生成）
```

## 安全说明

- 仅以二进制只读方式打开照片（`rb`）
- 不向照片目录写入任何内容
- 扫描结果仅保存在 `data/metadata.db`

## 许可

个人学习 / 本地使用。


## 项目截图

