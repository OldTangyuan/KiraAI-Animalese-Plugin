# Animalese（动物语）

KiraAI 插件：在你启用的会话里，为每条文本回复再附上一条 Animalese 风格的语音消息。

Text replies get an extra Animalese-style voice message in the sessions you enable.

| 项目 | 值 |
|---|---|
| 插件 ID | `animalese` |
| 版本 | `0.1.0` |
| WebUI 页面 | 插件 → 动物语（`/page/plugin/animalese/gallery`） |
| 许可证 | GPL-3.0（移植版），上游 MIT；详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) |

## 功能

- 原文本消息照常发送；语音是紧跟在文本之后、发往同一会话的另一条
  `animalese.wav`（audio/wav，16-bit 单声道）。
- 默认的 `procedural` 音色是纯本地程序合成的占位音色，**不需要音库**，开箱即用。
- 可以选用更好的音色：在插件页面用 Edge 朗读或 Windows 系统语音（SAPI）在本机烘焙音库，
  也可以上传 / 下载别人做好的音库。
- 插件页面可以试听已装好音库的音色、查看当前配置、烘焙音库、安装音库。

## 什么时候会发语音

语音由 `ON_MESSAGE_SENT` 钩子触发（[main.py](main.py) 的 `handle_message_sent`）。
只有**全部**满足以下条件时才会发：

1. 是正常 IM 回复流程里发出的一条 `MessageChain`，并且 `result.ok` 为真（发送成功）。
2. 该消息的 `sid` 在配置项 `sessions`（「启用会话」）名单内，按完整 sid 精确匹配。
   `sessions` 为空（默认）时不启用任何会话，不会发任何语音。
3. 这条消息链里没有 `Record` 元素（已经有语音就跳过，避免叠两条）。
4. 消息链里至少有一个 `Text` 元素，把文本拼接并 `strip()` 后非空。
5. 文本能解析出至少一个可读单元：汉字（按读音表）、英文单词（CMU 词典）、数字（中文读法）；
   标点、空白和 emoji 会被忽略。解析不出任何单元就不发。
6. 渲染得到非空音频并发送成功。

补充说明：

- 一条文本回复对应一条语音。语音是在文本消息发送成功后，另发一条 `Record`
  （文件名 `animalese.wav`，`base64://` 内联 WAV），并沿用同一个 bot 身份。
- 不是「替换文本」，也不是嵌在同一条消息里，所以聊天记录里会先看到文本、再看到语音。
- 不会触发自己：插件发送语音走的是 `ctx.send_message_chain`，不会再次触发
  `ON_MESSAGE_SENT`。
- 不适用的情况：用户自己发的消息；只有图片/表情等没有文本的消息；LLM 回复里已带
  `Record`；其他插件、工具或定时任务直接调用 `send_message_chain` 发出的消息
  （它们不经过这条回复发送流程）。
- 文本渲染或语音发送失败只会记日志，不会影响原文本消息。

## 安装

1. 通过 KiraAI 的插件安装入口安装本插件（或把整个 `animalese` 目录放到
   `data/plugins/animalese`）。
2. 安装依赖（KiraAI 在安装/更新插件时会自动执行 `pip install -r requirements.txt`；
   也可以手动执行，必须使用与 KiraAI 相同的 Python 解释器）：

   ```powershell
   .\venv\Scripts\python.exe -m pip install -r data\plugins\animalese\requirements.txt
   ```

   | 依赖 | 用途 | 何时需要 |
   |---|---|---|
   | `numpy>=1.26` | 音节 score、渲染、音频处理 | 必需 |
   | `edge-tts>=7` | 调用 Edge 朗读合成音库 | 烘焙 Edge 音色时 |
   | `miniaudio>=1.59` | 解码 Edge 返回的 MP3 | 烘焙 Edge 音色时 |
   | `pyworld>=0.3` | 烘焙时压平音高（WORLD 声码器） | 可选；没装时退化为简单的 F0 缩放 |

   `edge_tts` 是在烘焙时才延迟 import 的，所以缺它不会阻止插件加载，只会在烘焙时报
   `ModuleNotFoundError: No module named 'edge_tts'`。
   `pyworld` 虽然代码里是可选加速，但它在 `requirements.txt` 中被写成普通依赖，
   pip 会把它当必需项：它装不上时，同一文件里的 `edge-tts` / `miniaudio` 也会一起装不上。
3. 打开插件配置，在「启用会话」里加上要启用的会话，然后保存（必要时重载插件）。

如果依赖安装失败，请先看 KiraAI 日志里 `[plugin_installer] pip install failed ...`
那一行。常见原因是 pip 使用的索引/镜像不可用；可以在 KiraAI 系统配置里设置
`network.pypi_mirror`（写入 `data/config/system_config.json`、重启生效），或者修改所用的
pip 配置文件。

## 配置

配置定义在 [schema.json](schema.json)，保存在 `data/config/plugins/animalese.json`。
标有「覆盖」的项会覆盖所选预设里的同名字段。

| 配置项 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `sessions` | 多选列表 | `[]` | 启用会话。只有名单里的会话会收到语音；留空 = 完全静默 |
| `profile` | 字符串 | `procedural` | 音色预设：`profiles/` 下的预设名（如 `procedural`、`xiaoyi`），或 `.json` 路径 |
| `bank` | 字符串 | `""` | 覆盖预设里的音库目录；相对路径先按插件目录、再按插件数据目录解析 |
| `bank_root` | 字符串 | `""` | 预设找不到自己的音库时，按音库目录名到这里找 |
| `bank_feed` | 字符串 | `""` | 可下载音库列表 `catalog.json` 的 http(s) 链接或本地路径；留空不显示列表 |
| `pitch_hz` | 浮点 | `380` | 目标音高（Hz），界面范围 200–700；覆盖 |
| `speed` | 浮点 | `13` | 语速，音节/秒，界面范围 6–20；覆盖 |
| `pitch_jitter` | 浮点 | `0.2` | 每个音节的随机音高抖动，0–1；覆盖 |
| `tone_amount` | 浮点 | `0.35` | 普通话四声曲线幅度，0–1；覆盖 |
| `pause_scale` | 浮点 | `1` | 标点停顿倍率，0.5–2；覆盖 |
| `gain` | 浮点 | `0.9` | 输出峰值增益，0.3–1；覆盖 |
| `timbre` | 字符串 | `bank` | `bank` / `flat` / `warm` / `bright` / `dark`；覆盖 |

说明：

- 音库自带的音色已经做过均衡，使用音库时通常保持 `timbre = "bank"`。
- 预设文件里还有一个 `seed` 字段（默认 0），用于固定音高抖动的随机种子，没有暴露在界面上。
- 配置的 `profile` 文件不存在或读不出来时会回退到默认 `VoiceProfile`（pitch 380、speed 13、
  `bank` 为空，即程序化音色），并在日志里给出 warning。

## 音色预设（profiles）

每个预设就是一个 JSON 文件，位于插件的 [profiles/](profiles/) 目录，或者
`data/plugin_data/animalese/profiles/`。取 `profile` 的值时使用文件名去掉 `.json`
（如 `procedural`、`xiaoyi`）；已烘焙/安装的音库会自动在数据目录里生成同名预设。

预设字段：

```json
{
  "name": "xiaoyi",
  "bank": "../banks/zh-xiaoyi",
  "pitch_hz": 380,
  "speed": 13,
  "pitch_jitter": 0.2,
  "tone_amount": 0.35,
  "pause_scale": 1.0,
  "gain": 0.9,
  "timbre": "bank",
  "seed": 0
}
```

- `bank` 是音库目录（相对预设文件所在目录、`data/plugin_data/animalese/banks/`，
  或由 `bank_root` 查找）；留空表示使用内置的 `ProceduralBank`。
- 自带预设：`procedural` 是内置程序化音色；`xiaoyi`、`xiaoxiao`、`yunxi`、`yunxia`、
  `yunyang`、`yunjian`、`xiaobei`、`xiaoni`、`huihui` 指向需要自行烘焙或安装的音库。
  详见 [profiles/README.md](profiles/README.md)。
- 音库不存在的预设**不会出现在插件页面的音色库列表里**；如果当前配置的预设找不到音库，
  实际渲染会回退到程序化音色并记一条 warning（`Voice bank [...] not found, using procedural voice`）。

## 音库（banks）

音库本质是一个目录（通常放在 `data/plugin_data/animalese/banks/<id>/`）：

```
<bank>/
├─ manifest.json        # 必需
├─ carriers.json        # 可选（烘焙时写出的音节 → 载体字映射）
└─ units/
   ├─ ni.wav
   └─ ...
```

`manifest.json` 的格式（烘焙产物示例）：

```json
{
  "base_hz": 364.0,
  "sample_rate": 48000,
  "voice": "zh-CN-XiaoyiNeural",
  "license": "...",
  "units": {
    "ni": { "file": "units/ni.wav", "duration": 0.125 }
  }
}
```

- `units` 的键是不带声调的音节 key（读音表里的拼音；英文会折算到同一套音节），
  值可以是上面这种 `{ "file": ..., "duration": ... }`，也可以直接是文件路径字符串。
- 每个 WAV 的采样率必须等于 `manifest.json` 的 `sample_rate`；缺失的键会回退到内置的
  程序化音色单元（`WavBank` 的 fallback）。
- 烘焙/安装成功后，如果 `data/plugin_data/animalese/profiles/<bank_id>.json`
  不存在，会自动生成一个指向该音库的预设；把配置里的 `profile` 设成 `<bank_id>` 即可使用。

### 获取音库

**1. 在插件页面本机烘焙**

打开「动物语」页面 → 音库 → 选一个音源 → 开始生成。下拉框里有两类：

- **Edge 朗读音色**（需联网，需 `edge-tts` + `miniaudio`；装了 `pyworld` 会做音高压平）：
  8 个中文神经语音（`zh-CN-XiaoyiNeural`、`zh-CN-XiaoxiaoNeural`、`zh-CN-YunxiNeural`、
  `zh-CN-YunxiaNeural`、`zh-CN-YunjianNeural`、`zh-CN-YunyangNeural`、
  `zh-CN-liaoning-XiaobeiNeural`、`zh-CN-shaanxi-XiaoniNeural`）。
  它会把所有音节的载体字串成一段一次性请求，再按静音切回单音节。
- **Windows 系统语音（SAPI）**（仅 Windows，离线，使用 `System.Speech`，无需上述依赖）：
  列出系统里安装的 SAPI 中文语音（如 Huihui）。

烘焙大约有 400 多个音节，界面提示「几十秒到两分钟」。完成后会写入
`data/plugin_data/animalese/banks/<bank_id>/`，生成预设并重建试听。同一时间只允许一个
烘焙/安装任务。

**2. 上传音库 zip**

在页面选择 zip → 上传安装。zip 里 `manifest.json` 要在根目录，或放在唯一的顶层目录里
（例如 `my-bank/manifest.json`），`units/` 随之。页面当前限制选择 ≤ 8 MB 的文件；
后端安装校验最多 4000 个文件、解压后不超过 200 MB，并拒绝越界路径和符号链接。
上传时会按 `name`（缺省用 zip 名/音库目录名）生成音库 id，只保留字母、数字、`-`、`_`。

**3. 用链接下载安装**

在页面填音库 zip 的 http(s) 地址即可，由插件后端下载；也可以用 `bank_feed` 配置一个
`catalog.json`，页面会列出条目并支持一键安装。

`catalog.json` 可以是 `{ "banks": [...] }` 或直接是数组，条目字段：

```json
{
  "id": "zh-xiaoyi",
  "name": "小艺",
  "voice": "zh-CN-XiaoyiNeural",
  "units": 410,
  "size": 123456,
  "sha256": "可选，下载后校验",
  "license": "说明文字",
  "url": "https://example.com/zh-xiaoyi.zip"
}
```

`id` 必填；`url` 可以是相对 catalog 的链接；本地 catalog 时条目里的相对路径会被解析成
本地路径，且页面只允许安装 catalog 里声明过的本地路径。

**4. 手动放置**

把音库目录放进 `data/plugin_data/animalese/banks/<id>/`，或在配置里设置 `bank_root`
让插件按目录名查找。放进插件源码的 `banks/` 目录也能被列出，但运行时数据建议放在
插件数据目录。

## WebUI 页面

插件注册了页面 `/page/plugin/animalese/gallery`（左侧菜单名「动物语」）：

- **当前配置**：显示当前 `profile` 的音高、语速、音色，并可试听。
- **音色库**：列出所有音库就绪的预设，逐条试听。试听台词是
  `你好，世界！今天天气不错。`，预览会降到 16 kHz、最长 2.2 秒，音频缓存在
  `data/plugin_data/animalese/assets/previews/<id>.json`，试听目录在
  `data/plugin_data/animalese/assets/voices.json`，初始化时在后台生成。
- **音库**：已安装音库列表、可下载目录、本机烘焙、上传 zip / 链接安装、安装状态与进度。

页面用的接口（都在 `/api/plugin/animalese` 下）：

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/voices` | 当前配置与预设的试听目录 |
| GET | `/preview/{entry_id}` | 获取某个试听的 base64 WAV |
| GET | `/banks` | 已装音库、可用音源、依赖状态、任务状态、feed |
| POST | `/banks/install` | 提交安装（`zip` / `url`）或烘焙（`bake: {kind, voice, id}`） |

## 数据目录

运行期数据都在 KiraAI 的插件数据目录 `data/plugin_data/animalese/`（通过
`ctx.get_plugin_data_dir()` 取得，不回写插件源码目录）：

```
data/plugin_data/animalese/
├─ assets/
│  ├─ voices.json              # 试听目录
│  └─ previews/<id>.json       # 试听音频（base64）
├─ banks/<bank_id>/            # 烘焙/安装的音库
└─ profiles/<bank_id>.json     # 烘焙/安装后自动生成的预设
```

## 目录结构

```
animalese/
├─ main.py                  # KiraAI 插件入口：钩子、配置、API、页面
├─ manifest.json            # 插件清单
├─ schema.json              # WebUI 配置 schema
├─ requirements.txt
├─ profiles/                # 音色预设（+ README 表格）
├─ ui/                      # 插件页面（index.html / style.css / js/）
├─ animalese/               # 与宿主无关的合成引擎
│  ├─ score.py              # 文本 → 音节 score（汉字/英文/数字）
│  ├─ english.py            # 英文分析器（CMU 词典）
│  ├─ bank.py               # WavBank / ProceduralBank
│  ├─ bake.py               # 烘焙音库（Edge / Windows SAPI）
│  ├─ bankops.py            # zip / URL 安装、catalog 读取
│  ├─ render.py             # score → WAV
│  ├─ profile.py            # VoiceProfile 与取值校验
│  ├─ previews.py           # 试听库
│  ├─ text.py / wav.py / model.py
│  └─ data/                 # zh_readings.json、en_cmudict.tsv.gz 等生成数据
├─ THIRD_PARTY_NOTICES.md
└─ LICENSE
```

## 排障

- **烘焙报 `No module named 'edge_tts'`**：依赖没装上。看日志里
  `[plugin_installer] pip install failed for animalese`，用与 KiraAI 相同的
  Python 执行 `pip install -r data/plugins/animalese/requirements.txt`。
  `edge_tts` 是延迟 import 的，所以插件能正常加载、页面也能打开，只在真正烘焙时失败。
- **pip 报 `No matching distribution found for pyworld>=0.3`**：这不代表
  `requirements.txt` 没写这个库；更常见的是 pip 的索引/镜像不可用（例如镜像返回 403）
  或当前平台没有对应的 wheel。pip 对一份 requirements 是整批解析安装的，一个失败就全都
  不装，所以 `edge-tts`、`miniaudio` 也会缺席。换一个可用的 pip 索引，或在 KiraAI 系统
  配置里设置 `network.pypi_mirror`。
- **Edge 烘焙报 `Edge 切分失败：N 段 / M 音节`**：Edge 返回的音频切段数和音节数对不上，
  重试一次或换一个 Edge 音色。
- **SAPI 烘焙失败或没有系统语音**：仅 Windows 可用，且系统里要装有 `System.Speech`
  能用的语音；语音列表来自当前机器的已安装语音。
- **不发语音**：先确认 `sessions` 里有当前会话的 sid；再看该条回复是不是纯图片/表情、
  是否已经带 `Record`、文本里是否有可读的汉字/英文/数字；最后看日志里是否有
  `Failed to render Animalese audio` / `Failed to send Animalese voice message`。
  也可以先在「动物语」页面试听当前配置确认渲染正常。
- **烘焙后页面没出现新预设**：预设只有在音库目录存在且 `manifest.json` 有效时才会显示；
  当前配置引用缺失音库时会回退到程序化音色。
- **Edge 烘焙需要联网**；正文发送语音是纯本地渲染，不联网。

## 许可与来源

- 本移植版按 GPL-3.0 分发，见 [LICENSE](LICENSE)。
- 上游 `echo-plugin-animalese` 为 MIT 许可，移植与数据来源说明见
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- 插件不附带任何游戏音频或预烘焙音库；音库在安装后本地生成 / 安装。
- 由 Edge 朗读或 Windows SAPI 生成的音库音频来自 Microsoft 的语音服务，
  **再分发前需自行确认 Microsoft 的使用条款**（manifest 的 `license` 字段记录了来源）。

## 致谢

Animalese 的玩法与「音节 unit + 音高随播放速率变化」的设计参考了
`echo-plugin-animalese` 及 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 中列出的项目。
