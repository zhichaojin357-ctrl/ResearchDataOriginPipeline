# 2026-11-27 优化：Origin 生命周期、过度防御、架构拆分与原有作图缺陷

分支：`claude/optimize-architecture-20261127`。比较起点：`9ff69db`（`codex/eis-origin-fit-20261108` 的 HEAD）。
提交号只用于本次前后对照，不是永久基线。

## 1. 性能

所有计时都在本机同一环境、同一输入下取得：旧代码在独立 worktree 中运行，新代码在本分支运行，均为热启动后的墙钟时间。

| 场景 | 优化前 | 优化后 | 说明 |
|---|---:|---:|---|
| DRS + Tauc + `--uvvis-bundle`（真实 LL 数据，asset-only） | 46 s | 26 s | 一条命令共用一个任务自有的 Origin |
| 6 个产品一次运行（DRS、Tauc、PL、FTIR、EIS、Raman） | 旧代码不加 `--only-type` 会被预检拦下；逐个运行约 16 s/个 | 33 s（`--origin-workers 3` 为 30 s） | 只在第一个产品时启动 Origin |
| `scan` 数据目录（5,083 个文件） | 12.3 s | 3.7 s | 报告路径改为字符串比对；扫描器对每个文件只 `resolve` 一次 |
| `triage` 数据目录（5,083 个文件） | 40.0 s | 31.2 s | 表头规范化加缓存；716 个表格的读取结果与旧实现逐项一致 |
| 渲染一个 UNC 路径（`\\lab\data\...`） | 7.3 s | < 0.01 s | 不再对网络路径做 `resolve()` |
| OpenLab 厂商运行时首次解压（140 MB，390 个文件） | 85.4 s | 0.93 s | 解压时已逐个校验哈希，不再整体重读一遍（重读会触发 Defender 逐个扫描新写入的 DLL） |
| OpenLab 运行时缓存命中 | 0.34 s | 0.04 s | 只核对文件清单、大小和修改时间；任何不一致都退回完整 SHA-256 校验 |
| 全量 `pytest` | 190 s，1377 passed | 约 105 s，1391 passed，3 skipped | 用例数随删除遗留链路和新增用例而变化 |
| 全量 `pytest`（第二轮，笔记本静音模式） | 128 s | 75.9 s，1419 passed，3 skipped | 有一个用例每次空等 30 s：`ExternalOriginLaunch` 的启动/退出超时写成了默认参数，导入时就固定，运行时调整和测试替身都不生效；改为调用时读取，生产默认值不变 |
| 8 类产品的数据准备（不启动 Origin，静音模式） | 7.4 s | 4.5 s | 两处改动见下面两行 |
| 　XPS 拟合工作簿读取（30 个真实工作簿） | 3.45 s | 1.33 s | 定位实测信号列时，原来对每个"列×行"组合都调用一次 `iloc`，现在只整体转换一次；70 条记录逐项一致 |
| 　产品可见标签审计 | 约 100 万次 `casefold` | 标签只折叠一次；整份文件不含任何标签就跳过逐行扫描 | 真实产物和人工埋入标签的样例两种情况下，审计结果与旧实现完全一致 |

第二轮的计时都在笔记本静音模式下取得，绝对值偏慢；前后对照在同一模式下交替测量。

### 单个 Origin 产品的时间构成（DRS，约 16.8 s）

- 启动 Origin：4.7 s
- 第一次 `NewProject` 预热：3.3 s（之后每次只需 7–44 ms）
- 关闭 Origin：1.2 s

合计约 9.2 s，是每个产品都要付的固定开销，超过单个产品耗时的一半。现在一条命令只付一次。

并行导出的进程数默认按产品数自动选择：1–2 个产品共用一个进程，更多产品时取约 √(1.5n)，上限 5；也可以用 `--origin-workers N` 手动指定。

为什么取 √(1.5n)：为了准确识别本任务启动的 PID，各进程的启动必须串行（每次约 L≈4.7 s），而产品本身可以并行（每个约 P≈7 s）。k 路并行的耗时约为 T(k) ≈ k·L + ⌈n/k⌉·P，在 k ≈ √(nP/L) 处最小。

实测 6 个产品：1 个进程 33 s，3 个进程 30 s；2 个产品加合并图时并行反而更慢（26 s 对 37 s），因此 2 个及以下产品只用一个进程。顺序与并行两种方式的产物逐像素、CSV 和 JSON 完全一致。

## 2. Origin 运行架构

- `src/origin/operations.py`
  - `shared_origin_session()`：一条命令内复用同一个任务自有的 Origin 进程。每个产品开始和结束时都执行 `NewProject`，这一步同时释放已保存或已载入的 OPJU 文件锁。重置失败时关闭该进程，下一个产品重新启动 Origin。
  - `run_origin_jobs()`：可选的并行导出。每个线程初始化自己的 COM 套间，并持有独立的共享会话；调用线程本身也会保持 COM 初始化。
  - `_launch_origin()`：取消"只要有 Origin 在运行就拒绝"的做法。`Origin.Application` 配合 `DispatchEx` 总是新建进程，不会接入用户的实例。
    - 启动和 PID 识别在会话级命名互斥锁内串行完成。
    - 命名信号量把任务进程限制在 5 个以内，`RESEARCH_PIPELINE_MAX_ORIGIN` 只能调低这个上限。
    - 如果启动窗口内出现多个新 PID，任何一个都不强制结束。
  - `ExternalOriginLaunch` / `run_origin_helper_process()`：不经过 `connect_origin` 的启动（`originpro` 的 `OriginExt.Application`、PowerShell 的 `New-Object -ComObject Origin.Application`、Python 子脚本）在同一把锁和同一组槽位内识别自己的 PID，结束后只等待并回收这些 PID。
- 所有子命令都可以和用户自己开着的 Origin 并存。修改前，下列子流程在任何 Origin 运行时都会拒绝：通用表格作图（PowerShell 辅助脚本）、重开 OPJU 导出 600 dpi TIFF、XPS 异质结叠图、XRD 叠图、XRD 无标卡叠图、EPR 叠图、Mott/CHI 重绘、HPLC 标准曲线辅助脚本、`origin-test`。
- 修正一处风险：模板快照子进程结束后，旧代码会强制结束运行期间新出现的**所有** COM 启动的 Origin，可能误杀并行任务或用户的实例。现在子进程自己关闭 Origin，父进程只在子进程超时被杀时清理它报告的 PID。
- `src/core/template_product_builder.py`：产品主循环拆成三段，依次为准备数据、Origin 导出、按原顺序写验收结果、元数据和报告。
- 对照验证：DRS/Tauc/合并图、PL/FTIR，以及 6 产品顺序与并行运行，全部 PNG/TIF 的解码像素、CSV 字节和 JSON 内容都与旧代码产物或另一模式的产物一致。新增的字段除外。

## 3. 过度防御的清理

- asset-only 预检只检查本次配对计划实际生成的类型。修改前，只画 DRS 也会因为 Raman、Mott、XPS 非原位的历史证据问题直接退出。
- 不指定 `--only-type` 时，配对里没有的类型不再登记成"blocked 占位产品"。修改前会多出 10 个空产品，退出码也是 1。
- 历史验收证据的检查结果分成两类：
  - **阻断项**：证据中明确写了失败、人工审核未通过，或 OTPU、参考工程、证据文件本身的字节变了。
  - **记录项**（`evidence_gaps`）：旧 schema 根本没有记录的检查，只记下来，不阻断。
  - 依据：manifest 已用哈希锁定这些文件。用当前代码对 Raman、Mott-Schottky、XPS 非原位做全新同数据回放，三者都逐像素一致，保存重开和轴标题加粗检查也都通过。
- 删除不可达的遗留代码，共 1,863 行：
  - 已隔离的旧 XPS 原位链 `src/core/xps_in_situ.py`；
  - BET 合并作业链；
  - `template_product_common` 中的旧导出路径；
  - 若干没有任何引用的函数。
  - 文档写明有意保留的许可探针 adapter 和交互式复核函数，没有删除。
- `gc-calibration` 去掉了重复的"有 Origin 就拒绝"预检，进程归属统一由 `connect_origin` 负责。
- OpenLab 厂商运行时：仓库里仍保留压缩包，日常流程只用解压后的本地缓存（`.local_vendor_runtime/`）。缓存存在时完全不读压缩包；只有缓存缺失时才从压缩包解压一次。
- 第二轮：先由子代理逐个审计 triage、readiness、origin_batch、table_reader、style_assets、HPLC、EPR、XRD、processors 和 adapters 里约 132 处异常处理，再挑出会把程序错误伪装成"输入有问题"或悄悄换成默认值的几处修改。包住 Origin/COM 调用的那些属于有记录的规避手段，保留不动。
  - `triage` 解析探测：只包住读文件这一步，后续整理表头、列角色的纯 Python 代码出错时直接报错，不再记成"文件解析失败"。用全部 6,680 个真实数据文件对比新旧实现：结果完全一致，没有异常漏出。
  - `readiness`：宽泛的 `except Exception` 收窄为读取或解析会抛出的异常类型；JSON 顶层不是对象时如实报告，不再悄悄当成空对象；自动队列检查在解析失败时，与同类检查一样返回失败说明，不再直接崩溃。
  - `origin-batch`：处理后的 CSV 读不出来时，这一行判为失败，不再用"X/Y"当坐标轴标题继续作图；暂存目录没能清理时，在导出结果里写明保留的路径。
  - 样式快照：文件存在但损坏时直接报错，不再按"1 个图层、1 条曲线"登记。
  - NMR 适配器：已安装依赖包时，`peaklist.xml` 的解析错误不再被丢弃。
  - XRD 寻峰：删去一段走不到的二次 SciPy 寻峰代码。适配器已经跑过 `find_peaks` 并记录了回退原因，这段代码只可能返回空列表。121 个真实 XRD 文件的寻峰结果一致。
  - 新增 `tests/test_error_surfacing.py`。

## 4. 架构拆分

四个最大的模块按职责拆成子包，原文件保留为只做转发的兼容外壳，所有导出名称不变。

| 原文件 | 原行数 | 现在 |
|---|---:|---|
| `src/core/template_format_executor.py` | 约 14,000 | 346 行外壳 + `src/core/template_format/`（14 个模块） |
| `src/core/template_product_builder.py` | 8,552 | 421 行外壳 + `src/core/template_builder/`（14 个模块，表格按仪器族分开） |
| `src/core/origin_style_assets.py` | 3,479 | 117 行外壳 + `src/core/style_assets/`（5 个模块） |
| `src/origin/operations.py` | 3,387 | 761 行（进程、会话、共存）+ `src/origin/ops_mixins/` + `src/origin/legend_layout.py` |

- 同时去掉了重复代码：十几处几乎相同的"OTPU 绑定合同校验""样式循环""失败结果拼装""SHA-256 校验"合并成共用函数。
- 几个数百行的超长函数（自适应 OTH+JSON 导出、OTPU 工作簿填充与后处理、同数据回放、XY 模板作图、HPLC 分析）按阶段拆成私有函数。
- 测试的替身（monkeypatch）都改为打在实际定义的子模块上。另加了一道护栏，防止单元测试意外启动真实 Origin。
- 这部分由 Gemini 在独立 worktree 中完成，合并前逐项复核：
  - 用 AST 比对所有函数：475 个原样搬迁；84 个只是改成"子模块.函数名"的写法；其余逐个阅读。复核时发现三处值得留意的地方，均确认等价：
    - EPR 样式循环原来写死 `% 3`，前面已限定恰为 3 条曲线；
    - EIS 新增的 `source_series_count` 检查，与 14 份绑定合同的实际数值一致；
    - Raman 工作簿报错文案逐字一致。
  - 5 个被拆开的超长函数逐条比对语句：原有语句全部保留，新增的只有调用、传参和返回；60 多条失败分支的报错文本一条不少。
  - 自写的未定义变量检查和"参数被重新赋值却没返回"检查，在拆分后的代码里都是 0 处。

第二轮又拆了四个大文件。这次没有保留转发外壳：编排函数和测试替身打到的函数留在原文件，叶子函数搬进新模块后再导回原文件，所有原有导入路径不变。

| 原文件 | 原行数 | 现在 |
|---|---:|---|
| `src/core/hplc_analysis.py` | 2,323 | 1,111 行 + `src/core/hplc/` 中的 `sample_names`、`peak_matching`、`repeats`、`report_rows` |
| `src/core/hplc_openlab.py` | 2,124 | 940 行 + `src/core/hplc/` 中的 `openlab_xml`、`openlab_workbook`、`openlab_publish` |
| `src/processors/calculations.py` | 1,899 | 同名包 `src/processors/calculations/`，按数据类型分为 13 个模块（BET、EPR、HPLC/LC、Mott-Schottky、XPS、UV-vis 等），`__init__` 保持原导入路径 |
| `src/core/template_format/otpu_binding.py` | 2,062 | 95 行（只留分发函数）+ `src/core/template_format/bindings/`：共享的合同校验，以及 10 个按数据类型划分的绑定准备模块 |

- 由 Sonnet 子代理在独立 worktree 中完成，我独立复核：
  - 用 AST 逐个比对拆分前后的全部顶层定义，HPLC 117/117、calculations 99/99、otpu_binding 24/24 原样保留，没有改动、遗漏或新增；
  - otpu_binding 拆分后，BET 真实 Origin 产品与拆分前的预览图逐像素一致；
  - 测试只改了一处 monkeypatch 目标（函数已搬到 `src/core/hplc/repeats.py`），测试逻辑不变。
- 用真实数据对比新旧代码：
  - HPLC：27 组 OpenLab 数据、551 次进样，结果除时间戳外完全一致；另有 33 个目录在新旧代码下以同样的错误失败。
  - `run.py process --no-origin`：覆盖 9 类数据的 13 组样例，23 个处理后 CSV 逐字节一致，`metadata.json` 去掉时间戳和路径后一致。

第三轮拆了 Origin 导出路径上的两个超长函数：

| 函数 | 原行数 | 现在 |
|---|---:|---|
| `export_oth_json._apply_saved_theme_policies_and_legend` | 442 | 198 行。按产品分支的坐标轴、拟合辅助线、图例和一致性参考选择，移到新模块 `src/core/template_format/oth_json_product_policies.py`，图例策略改成按产品查表分派 |
| `axis_ranges._apply_embedded_snapshot_data_axis_range` | 406 | 61 行的分派函数，外加 XRD、光电流、PL、UV-vis/EPR、EIS 五个独立函数（与已有的 Mott、BET 函数写法一致） |

- 自适应策略函数原来没有直接的单元测试，因此先写了一个行为对照：
  - 用记录调用的替身替换它调用的约 30 个 Origin 操作，对 14 种产品 × 是否走 OTH+JSON × 是否自适应系列数 × 坐标是否改变的所有组合，逐一在每一步注入失败，共 2,164 种情况；
  - 新旧代码的调用顺序、参数和返回值完全一致；
  - 反向验证：故意把 FTIR 的处理函数换成 PL 的，对照能检出 92 处差异，说明 0 差异的结论可信；
  - 一致性参考选择的 168 种组合也一致；另加 8 个单元测试。
- axis_ranges 是纯搬迁：用 AST 比对，五个分支的语句与原来逐条相同，其余 10 个函数没有改动。
- 真实 Origin 对比（拆分前提交 4ffc9a7 与拆分后，同一组 11 个产品）：
  - 自动路线：两边都是 11/11 通过，22 张 PNG/TIF 逐像素一致；
  - 强制 OTH+JSON 路线：两边都是 8 个通过；BET、EIS、Mott 三个本来固定走 OTPU 的绑定在两边同样被拦下，属预期；16 张图逐像素一致。

随后又拆了两个约 500 行的函数：

| 函数 | 原行数 | 现在 |
|---|---:|---|
| `export_otpu._export_verified_graph_template_product_with_origin` | 506 | 12 行，按"准备→作图与样式→保存/重开审计→导出与发布"四个阶段调用，阶段间用一个小的运行状态数据类传递 |
| `dispatch._resolve_origin_style_execution_route` | 507 | 116 行。显式 OTPU、显式 OTH+JSON、自动三条路线及自动路线的三个分支各成一个函数；原来的闭包改成一个只解析一次的小类 |

- OTPU 导出：同样用记录调用的替身对照。覆盖 12 个固定绑定产品，场景包括遮罩、数据快照状态、辅助线、坐标是否改变、标题、一致性是否失败，并在每一步注入失败，共 33,576 种情况；新旧调用顺序和返回值完全一致。故意破坏一处后能检出 13,368 处差异。
- 路线选择：由 Sonnet 子代理在独立 worktree 中完成，我复核了代码，并重新跑了它的对照：1,593,168 种情况、0 差异。
- 四处拆分合在一起后，再用真实 Origin 与拆分前提交 4ffc9a7 对比：
  - 主数据：自动路线 11/11、强制 OTH+JSON 8 个通过；
  - 压力数据：Mott 7 个频率、BET 无图例条目，2/2 通过；
  - 共 42 张图逐像素一致，24 个产品的路线选择记录逐字一致；
  - 全量 pytest：1457 通过、3 跳过。

第四轮拆了另外三个 300 行以上的函数，由我、Antigravity 和 Sonnet 子代理分头完成，各在独立 worktree 中：

| 函数 | 原行数 | 现在 | 完成者与验证 |
|---|---:|---:|---|
| `export_oth_json._save_reopen_and_audit_saved_graph` | 362 | 86 | 我。拆成重开、XRD/Tauc 检查、当前数据检查、逐产品样式检查、BET/光电流轴标题、一致性审计六步。替身对照共 85,696 种情况，调用顺序、返回值和键顺序完全一致（故意改坏后检出 1,088 处）。真实 Origin 与 4ffc9a7 对比：42 张图逐像素一致，24 个产品的 264 个审计字段逐字一致 |
| `processors/base.process_table_dataset` | 353 | 48 | Antigravity（Neon 编排器）一次完成。原来重复两到三份的"写处理后 CSV"和"Origin 导出"合并成共用函数，我逐份核对过原副本完全相同。真实数据：10 类数据 `run.py process --no-origin` 新旧输出 124/124 个文件一致（我独立重跑确认）；定向测试 226 项前后一致 |
| `xps_heterojunction._build_direct_origin_xps_script` | 314 | 44 | Sonnet 子代理。按脚本段落拆成 8 个函数。先截取了真实 BOBC/CWO/BC 数据下这个函数的 9 次实际调用参数，再加 45 个变体：生成的 Origin 渲染脚本 54/54 逐字节一致（我独立重跑确认，故意改坏一个字符后 54/54 全部检出）。交给 Origin 的只有这段脚本，所以不必再跑 Origin |

子代理顺带指出的几处现状（行为未改，留待确认）：
- XPS 中样品名缺失的峰会被归到一个从不绘制的分组；
- XPS 渲染脚本设置坐标轴属性失败时静默忽略；
- XRD 处理在数值为空、相匹配被跳过时，`metadata.json` 仍会记录相匹配参数。

去重：
- **共享事务模块**：JEOL EPR 导出和 EPR 叠图原来各有一套几乎相同的"暂存→备份→安装→失败回滚"事务代码，现在合并为 `src/core/staged_publish.py`，两边原函数保留为薄包装，测试替身打到的名字照样生效。
  - 两个模块各减少约 100 行；新增 12 个故障注入测试，覆盖中途失败回滚、回滚本身失败、目标已存在、目标变成目录、删除目标等情况。
  - 真实 JEOL 数据新旧对比：9 个 xlsx 单元格值完全一致。
  - HPLC 的发布事务还要处理整目录安装、按文件和目录分别备份，报错顺序和文字也不同，硬合并反而更绕，因此保留原样。
- **四份 `_to_float` 合并**：四个模块各有一份逐字相同的 `_to_float`，与 `template_numeric._finite_numeric_value` 行为相同，改为导入后者。

## 5. 修正原本就不正确或不通过的作图

| 问题 | 原因 | 修正与验证 |
|---|---|---|
| PL、FTIR、EIS 外观正确，却被判 blocked（`legend_bold_matches_exemplar`） | 原生关联图例 `\l(n) %(n)` 的粗体写在列的长名称里，读回只检查了图例文字本身 | 读回时把 `%(n)` 链接解析成 `legend.linked_text$` 后再判断；三者改判 accepted，图片与旧产物逐像素一致 |
| EIS 没有用配对里指定的文件 | 目录启发式扫描会自己挑一组 8 条曲线的"文件族"；解析失败的文件会被悄悄换成另一个日期的数据 | 只用配对里的文件并保持原顺序，图例用 `legend_entries`；解析失败时明确报错 |
| EIS 横轴读数小了 1000 倍（显示 0.000–0.035 kΩ） | 模板按 Ω 存数据并把刻度除以 1000，而产品写入的已经是 kΩ | 刻度除数改为 1；当前数据范围按模板纵横比放宽，图例回到右上角。真实 Origin 验证读数为 0–30 kΩ，判 accepted |
| EIS 图例边框颜色误报 | 两边都不画边框，却比较了 Origin 存储的默认边框颜色 | 不再比较看不见的部件的颜色 |
| Raman、PL、光电流的图例用的是文件名 | XY 显式文件路线没有读取 `legend_entries` | 显式文件路线改用配对里的样品名，MoSe₂ 的下标也正确 |
| XPS 原位回放的填充是灰黑渐变，参考是蓝/粉渐变 | 应用样式快照时，`set -c` 把 OTPU 自带的填充颜色重置成了自动色 | 回放前读取模板的填充色，只恢复被冲掉的那几项；结果与参考逐像素一致 |
| XRD 回放图例线段两端是圆头，参考是平头 | 参考工程首行图例是一条单独画出的平头线段加文字；正式产品已按要求改用原生图例 | 只在回放中按绑定合同复原这组对象；结果与参考逐像素一致。正式产品继续使用原生图例，线段仍为圆头 |
| XPS 异质结叠图的样品名显示成 `BiOBr□.□Cl□.□`，字体也不是 Arial | 标签用了 Unicode 下标字符，字体里没有这些字形；字体写死为编号 67，不同电脑上对应不同字体 | 下标改用 Origin 富文本 `\-(0.5)`，字体按名称取 Arial（与已审核的 XPS 模板一致）；PNG 与 600 dpi TIFF 均已实际查看 |
| XPS 异质结叠图的线条、坐标轴和填充与已审核模板不同 | 旧渲染器每个组分画 16 层渐白色带；`set -lw` 和坐标轴 LabTalk 没有生效，线条和坐标轴都很细，也没有刻度 | 按同一组数据的已审核 XPS_non_in_situ 图对齐：3 pt 线、3 号粗细坐标轴（有主次刻度、无刻度值）、粗体富文本标签、不显示纵轴标题；填充改为与参考一致的"峰顶为组分原色、往基线逐渐加深"的渐变（从参考 600 dpi 图实测：色相不变、亮度降低约 0.23，16 层逼近，实测色差在几个 RGB 单位内） |
| 真实数据的 BET 被拦下（`legend_bold_matches_exemplar`），图本身正确 | 上一轮为修 PL/FTIR/EIS，产品一侧改读解析后的图例文字；而 BET 参考图例的第 3–6 行是没有标记的链接 `%(3)`，粗体写在列名里，快照读不到，参考一侧因此被判为"非粗体" | 参考图例中无法从快照判断的链接行不再参与比较，只按明确标记的行判断；真实数据 BET（BOBC/CWO/BiCu）恢复 accepted |
| Raman 换成新样品时曲线全部挤在底部，还残留参考样品的 900 cm⁻¹ 虚线，但仍判 accepted | 固定模板沿用参考图的绝对纵轴范围（−10000 至 60000），而参考数据是用户手工错开过的 | 从参考图自身数据反推出版式：原始强度不归一化，上层曲线整体上移，下层不动，中间曲线放在第二图层用独立纵轴。按参考图中三条曲线各占纵轴的比例，为当前数据计算纵轴范围和上移量；用参考数据计算时与原图一致（纵轴 −10000 至 60000，上移约 43806）。上移量写入元数据，处理后 CSV 保留原始值。真实 Origin 验证新样品 accepted |
| 20260121 的 EIS 文件（Z60W 格式）因"表头没写单位"被拒绝 | 只认 `ZPlotW Data File` 标头，不认同一厂商的 `Z60W Data File` | 同一文件夹里每个 Z60W 文件与另存的带 Ω 标注的文件逐点完全相同（8 个样品，各 71 点），据此确认单位为 Ω，两种标头都按 Scribner 格式读取；没有任何厂商标头的文件仍必须写明单位。真实 Origin 出图 accepted |
| 样品编号 `B3`、`B9` 在图例里被排成下标 B₃、B₉ | 单个元素符号加数字一律被当作化学式 | 单元素只对真实分子（O₂、N₂、Cl₂、S₈、C₆₀ 等）加下标；多元素化学式不受影响 |
| `XPS_non_in_situ` 真实数据结合能错位与图例名不随配对更新 | 多表数据原按首表结合能网格直接对齐，遇 0.3 eV 位移产生错峰/NaN；分峰映射固定按列顺序而非高/低结合能；未优先读取配对 `legend_entries`（如 `BC` 未显示为 `BiCu-10`） | 共用一列 X 时按结合能数值逐点对齐（不插值，只保留各样品共有的能量点；共有点不足一半时报错），分峰按结合能高者在前归位；按 `source_file` 优先匹配配对 `legend_entries`（旧表回退）并对计划元数据路径脱敏；补 3 项单测并通过真实 Origin（`BiCu-10` 164.98/159.68 eV、`BiOBr0.5Cl0.5` 164.68/159.38 eV）与看图验收 |
| `Mott-Schottky` 真实数据误报 `legend_frame_matches_exemplar` | 参考模板 `Mott_Schottky.opju`/`.json` 的图例为白色边框（`borderColor=18`）+ 透明填充（`fillColor=-4`，`border=0/frame=0/fill=0`），视觉上无边框，而自适应无框图例为 `background=0, borderColor=-4, lineWidth=0`，旧校验仅认 `-4` 边框为透明 | 新增 `_legend_frame_effectively_invisible`（将“白边/零可见线宽 + 透明填充 + 无开启框线”同样视作视觉无边框），并在 `_legend_frame_matches_exemplar` 按可见性等价比对，保留真实有框差异阻断；补 3 项单测并通过 7 曲线真实 Origin `accepted` 与看图验收 |
| `photocurrent` 真实数据报 `No collision-free native legend position is available` 及变范围轴标题偏移 | 参考模板预留约 30.2% 顶部留白，而通用坐标范围裁剪仅留约 6.9%，曲线占满四角导致原生图例无法避让；重居中横/纵轴标题时未重置 `attach=1` 导致标题脱离或丢失 | 新增 `_photocurrent_y_bounds`（同数据回放分支不变，换数据时按模板顶部留白比例提供 32%–55% 上边距）；重居中轴标题时显式设置 `xb.attach=1; yl.attach=1;`；补 3 项单测并通过 3 组真实 Origin 配对 `accepted` 与看图验收 |
| `XRD` 正式产品路线图例字号/多行异常与 `oth-json` 验收失败 | `xrd_policies` 将自适应原生图例覆盖为 22 pt 粗体（模板为 26 pt 常规）且未同步 `legend.x/y` 到 `audit_numeric_values`；`objects_io` 把多行关联图例换行压成空格；`export_base` 在离线 `oth-json` 仍强载参考 OPJU；`tables_xrd` 未读配对 `legend_entries` 且无卡片时崩溃 | 保留原生关联图例规范，恢复 26 pt 常规字号与 `\r\n` 多行换行，同步 `audit_numeric_values` 图例坐标；支持配对 `legend_entries` 与无标准卡片回退；解除离线 `oth-json` 对参考 OPJU 的强制依赖（保留结构/样式/标准卡片读回门禁）；补 4 项单测并通过 3/4 样品真实 Origin `accepted` 与看图验收 |
| 上一轮 8 张真实数据图判 accepted，看图却有 3 张不合格 | 验收只核对样式和数据是否写进了 Origin，从不检查数据有没有画在框外 | 新增硬检查：读回重开后图上实际绘制的数据，横轴窗口内的点若被纵轴截掉即判 blocked，并写明被截曲线和点数。被屏蔽的点、隐藏的曲线槽位、第 2 图层不判。模板有意截取的横轴窗口（FTIR 400–1000 cm⁻¹、PL、XRD、EPR）只计数、不拦截 |
| Mott-Schottky 新数据的曲线出框，曲线颜色重复 | 换数据后仍沿用模板固定坐标范围；超过 5 条曲线时循环使用参考的 5 种颜色 | 固定 OTPU 和自适应两条路线：可见（未屏蔽）数据都落在模板范围内时保持模板；否则只放宽被超出的那根轴，刻度改为 1/2/5 步长，轴标题重新居中，然后再画辅助线、放图例。第 6 条起的曲线使用不重复的颜色。7 个频率真实出图：纵轴 0–500（×10⁸），1000 Hz 完整显示，颜色无重复 |
| 用户配对的 5 个 Mott 文件被静默换成另一文件夹里的 7 个 | `_mott_pairing_needs_repair` 只要参考 OPJU 路径里没有"莫特肖特基"就判定配对需要修复，项目内已审核的参考也被误判 | 项目已审核的参考不再"修复"；任何修复都保留用户明确指定且存在的数据文件，只替换参考 OPJU。上一轮 Gemini 的 Mott 验收（7 曲线 accepted）用的正是被替换的数据 |
| XPS 曲线两端分峰掉到 0；BC 的背景线画在实测数据上方 | Avantage 在拟合区间外把分峰写成 0（几乎每张表的首尾两行，BC Bi 4f 表 11 行）；BC Bi 4f 表的 `Backgnd.` 是两个分峰背景之和（2 倍，139 行） | 拟合区间外的零分峰取该行背景值（峰贡献为 0）；背景也被写成 0 的行，按 Shirley 背景在区间外保持端点值的定义，取最近的区间内背景值，保证各角色曲线行范围一致。拟合区间内背景恰为分峰的整数倍时除回，非整数倍只记人工检查。修正写入记录、人工检查清单和产品说明。核对了 30 个真实工作簿，只有这一张表的背景是成倍的 |
| EPR 新数据的波谷被底边框截掉，上一轮却判 accepted | 固定 OTPU 路线只把横轴调到数据范围，纵轴始终沿用模板的 −500 到 1300 | 横轴设好后读回 Origin 处理后（基线、平滑、错开）实际绘制的曲线：横轴窗口内的点都在模板纵轴内就保持不变，否则放宽纵轴并重新居中纵轴标题；一致性检查在这种情况下放行纵轴范围 |
| BET 第一个样品的图例显示仪器列名 "Quantity Adsorbed / Desorption" | 绑定代码把参考图第一种材料的列名写死成仪器列名 | 每条曲线都用样品名加"(Adsorption)/(Desorption)"。参考的纵轴标题 `(%(?Y))` 链接到第 1 列 Y 的列名，因此改为写入它在参考图中显示的文字 "Quantity Adsorbed (cm3/g STP)"，并在重开后核对 |
| 用户自己的 5 文件 Mott 配对报"找不到不冲突的图例位置" | 图例布局检查把所有图形对象都按外接矩形处理。Mott 拟合辅助线（Origin 里名为大写的 `RDOP_MOTT_FIT_n`）是长斜线，外接矩形覆盖了左上大片空白，图例无处可放。修好"静默换数据"之后这个问题才暴露 | 辅助线按线段本身判断是否和图例相交；Mott 的图例位置和光电流、BET 一样视为随数据变化的字段。在保存下来的失败图上核对了对象几何。真实 Origin：5 文件配对和 7 频率压力测试均 accepted |
| EPR 幅度大的曲线伸进相邻曲线；换数据后样品名压在曲线上 | 错开量取"峰峰值中位数 × 0.85"，从不检查交叉；DL1–DL3 样品名固定在只适合参考错开量的坐标上 | 三处错开规则（Origin 的三曲线已审核脚本、通用脚本、EPR 叠图流程）都只在相邻曲线会在同一磁场处交叉时才加大错开量，并留出小间隙；本来不交叉的数据错开量不变。每个样品名保持 X，移到自己曲线在标注范围内最高点的上方，不进入上一条曲线；顶部标注会超出图框时抬高纵轴。真实 Origin 看图：三个样品名都在各自曲线上方，曲线互不交叉 |

13 类固定模板同数据回放的终验结果：全部 `fresh_project_same_data_match`。其余 11 类的生成图与旧代码逐像素一致；XPS 原位和 XRD 由不一致变为与参考逐像素一致。

## 6. 遗留问题

- Raman 只有恰好 3 条曲线时走固定模板路线（上述错开版式）；曲线数不是 3 时走自适应路线，该路线对 Raman 的图例映射仍会失败。
- EIS 固定模板有 8 个曲线槽位，只有其中 3 个是可见的；配对里给 8 个文件时，只显示落在可见槽位的 3 条。
- Mott-Schottky：固定模板有 5 个曲线槽位，其中 3 个可见。用户配对的 5 个文件（也就是参考自身的数据）因此只显示 1500、2000、2500 Hz，和已审核的参考一致。截距标注（如 "−1.04 V"）可能被辅助虚线穿过。
- BET、Mott-Schottky 的配对 `legend_entries`（如 BiOBr0.5Cl0.5、"1500Hz BiOBr0.5Cl0.5"）目前没有用到，图例仍取文件名里的材料或频率代号。试过改用这些名称，但名称太长，6 行或 5 行图例找不到不和数据或图框冲突的位置。规则不允许缩小字号或改画布，需要决定版式（两列图例、换行或缩写）。
- XPS 非原位叠图：下方样品的峰位标注会压到上方样品的基线，样品名会压在自身曲线上。两条曲线之间放不下两行标注，需要调整版式。
- EPR：现在只保证相邻曲线在同一磁场处不交叉，幅度大的曲线仍会伸进上方曲线波谷之间的空隙。若要像参考图那样整条分开，所有 EPR 产品的间距都会变大，需要你决定。
- 1000 Hz 的 Mott-Schottky 原始测量相位为 +51°（感性），工作簿里算出的电容为负，1/C² 比其他频率大约 20 倍。这是测量本身的问题，不是读取错误；用户自己的配对本来就没有选它。

## 7. 验证记录

- 第二轮全量 `pytest`：1449 passed，3 skipped（74.7 s，静音模式）。
- 第二轮真实 Origin（输出在 `output/claude_fix3_verify/runs`），配对用户自己的数据，共 11 个产品：
  - 主配对（main2）：BET、XPS 原位、XPS 非原位、XRD、EIS、UV-vis DRS、PL、光电流、FTIR 判 accepted。
  - EPR 最初被新门禁拦下，波谷确实被截；修复后（epr3）accepted，曲线全部在框内。
  - 压力测试（stress）：Mott 7 个频率、BET 不给 `legend_entries`，均 accepted。
  - Mott 用户 5 文件配对（mott_fix_main）和 7 频率（mott_fix_stress）在图例布局修复后均 accepted。
  - BET 两组重跑（bet_main、bet_stress）：accepted，纵轴标题恢复为审定文字。
  - 以上预览图均已逐张查看。
  - 上一轮 Gemini 的验收结论有两处不成立：Mott 用的是被替换的数据，EPR 有截断。
- 收尾阶段全量 `pytest`（分支 `gemini/finish-real-data-20261127`，提交 `81f0975`）：`1416 passed, 3 skipped`（98.75 s）；新增针对 `XPS_non_in_situ`、`Mott-Schottky`、`photocurrent`、`XRD` 正式路线的回归单测。
- 收尾真机 Origin 复验（`template-format-products --asset-only --with-origin --origin-workers 1`）：4 项修复类（`XPS_non_in_situ`、`Mott-Schottky`、`photocurrent`、`XRD`）及 4 项已通过类型非回归抽查（`UV-vis DRS` 使用 `bob.TXT`/`bvo.TXT`/`bv7.5%.TXT`、`FTIR`、`PL`、`BET`）共 8 个产品全部 `accepted`（`accepted_count=8, blocked_count=0, failed_count=0`，`visual_acceptance=True`，`label_audit_pass=True`），并经全部 8 张预览 PNG 实图查看确认无误。
- 早前架构拆分阶段全量 `pytest`：1391 passed，3 skipped，69 subtests passed。
- 真实 Origin，以架构拆分前的 `a7cd84f` 为基线：
  - 13 类同数据回放：13/13 `fresh_project_same_data_match`，52 张图逐像素一致；
  - 6 产品固定 OTPU 路线与自适应 OTH+JSON 路线：14 张图、28 个 CSV 全部一致，JSON 只差 Raman 阻断记录里 traceback 的文件名。
- HPLC：55 组真实 OpenLab 数据，拆分前后的分析结果除时间戳外完全一致（另有 2 组数据本身解码失败，前后一致）。
- 与 Origin 并存：先手动打开一个 Origin 模拟用户窗口，再依次运行通用 FTIR 作图、XRD 无标卡叠图和 XPS 异质结叠图。三者均成功，模拟窗口始终存活，结束后没有残留的任务进程。
- 更早一轮的真实 Origin 验证：DRS/Tauc/合并图、PL、FTIR、EIS（20260202 参考曲线）、Raman、6 产品顺序与并行。
- 像素比对脚本修正：最初的对照脚本对 RGBA 图像调用 `getbbox()`，只看到透明通道，会把任何不透明图片都判为一致。修正为 NumPy 逐通道比较后，以上所有对照全部重新跑过，结论不变。
