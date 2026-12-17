# 食序 · 智能饮食规划

面向有日常饮食管理需求的用户，提供「填写画像 → 描述饮食需求 → 生成一日三餐 → 记录实际摄入 → 查看统计」的本地课程设计原型。空数据库启动后会初始化 84 道菜品、71 种食材和两个演示账号。

## 本地运行

需要 Python 3.11+。从旧版更新时，将新代码覆盖到项目目录，保留自己已有的 `.env`，启动已有的 MySQL 服务。在项目目录使用运行项目的同一个 Python 安装依赖。

```powershell
python -m pip install -r requirements.txt
python run.py
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，点击 **进入演示**。也可以用 `demo`（普通成员）或 `admin`（菜库管理员）登录，密码均为 `food-demo`。管理员可添加菜品、选择食材和用量、上传菜品图片。端口被占用时可用 `python run.py --port 8001`。

初次演示建议：

1. 从个人画像设置能量目标和常设忌口，例如勾选花生。
2. 在饮食规划页输入「帮我安排三餐，清淡一点，不吃虾仁」；查看三餐克数、营养范围与搭配理由。
3. 点击某道菜的「记一餐」，录入实际份数和就餐日期。在饮食记录页查看按日期和餐次汇总的能量及规划历史。
4. 尝试「我最近在健身，早餐一定要有鸡蛋，午餐想吃鸡胸肉，全天蛋白质至少90克，晚餐少吃主食」或「吃全素，别放豆制品和小麦」。

API 调试入口：[Swagger UI](http://127.0.0.1:8000/docs)。业务接口使用登录接口返回的 Bearer Token。

## 组件与数据

```mermaid
flowchart LR
  Web[中文网页] --> API[FastAPI / REST]
  API --> Agent[Agent：解析需求与编排]
  Agent --> Goal[工具一：计算每日营养范围]
  Agent --> Solver[工具二：筛选并搜索三餐组合]
  Goal --> Solver
  SQL[(MySQL：画像、食材、菜品、记录、规划结果)] --> Agent
  Solver --> Explain[生成营养对比和推荐理由]
  Explain --> SQL
  SQL --> Outbox[事务内保存待同步文档]
  Outbox --> Docs[(本地文件或 MongoDB：执行文档)]
  API --> SQL
```

| 组件 | 入口 | 作用 |
| --- | --- | --- |
| 前端 | `frontend/` | 独立页面、视图和 API 调用；开发时由后端顺带提供静态资源 |
| Agent | `backend/agent.py` | 编排中文需求解析、营养目标计算和规划搜索。可以配置在线大模型解析文本，并用本地解析保留明确条件和处理服务不可用的情况 |
| 营养计算 | `backend/nutrition.py` | 根据年龄、体重、身高、计算用性别和活动量估算每日能量及三大宏量营养素范围 |
| 约束规划 | `backend/planner.py` | 叠加画像忌口、勾选忌口、全天和分餐忌口，在菜库中搜索三餐和份量。必选食材与明确给出的营养上下界参与硬性筛选，偏好用于排序 |
| MySQL 数据库 | `backend/schema_mysql.sql`、`backend/mysql.py`、`backend/storage.py` | 保存全部业务实体，使用手写参数化 SQL、InnoDB 事务、外键、多对多关联、营养视图和记餐统计触发器 |
| 执行文档 | `backend/documents.py` | 将自然语言需求、解析条件、营养目标、工具调用、搜索统计和解释按方案 ID 保存到本地 JSON 或 MongoDB |
| 文档同步 | `backend/plan_service.py` | 关系库同一事务保存规划与同步任务，定时重试，执行文档按方案 ID 幂等写入 |

MySQL 中主要数据表如下。

| 数据 | 表 |
| --- | --- |
| 账号、角色、会话 | `users`、`sessions` |
| 用户画像、忌口 | `profiles`、`profile_exclusions` |
| 菜品、食材、配方 | `dishes`、`ingredients`、`dish_ingredients` |
| 饮食记录、日餐次汇总 | `intake_records`、`intake_daily_meals` |
| 规划结果、三餐明细 | `plans`、`plan_meals` |
| 待同步的 Agent 文档 | `document_outbox` |

`plans` 保存规划摘要、营养汇总和完整 JSON 快照，`plan_meals` 保存每餐与菜品的关联、份数、克数和营养结果。执行文档暂时写入失败时，已提交的规划仍可读取。后台每 5 秒重试一次，进程重启后也会继续。

如果忌口导致某个餐次无可用菜，页面会显示缺少的餐次。全部食材都排除、要求必吃同时又忌口同一种食材、明确给出的全天营养区间无法满足时，页面会提示核对条件。找到符合硬性条件的组合后，页面会标出偏离推荐营养区间的项目。每次规划一天，每餐选一个组合餐盘。近期记录用于减少重复。

能量计算参考 [Mifflin–St Jeor 静息能量公式](https://pubmed.ncbi.nlm.nih.gov/2305711/)；宏量营养素以 [成人 AMDR](https://www.canada.ca/en/health-canada/services/food-nutrition/healthy-eating/dietary-reference-intakes/tables/reference-values-macronutrients.html) 为参考。活动量系数、目标调整、份数和区间容差是原型参数；菜品成分为演示数据。原型仅用于课程演示，不适用于临床食谱或核验食物过敏风险。

## 新环境配置

安装依赖，复制连接参数模板，再填写自己的数据库账号。程序会自动加载项目根目录的 `.env`，同名环境变量优先。MySQL 数据库需要提前创建，应用账号需要该库的建表、视图、触发器和业务读写权限。

如果使用已有的 MySQL 5.7.8+／8.x 服务，直接在 `.env` 中填写连接参数。数据库名默认为 `food_sequence`。留空 `FOOD_MONGO_URI` 时，执行文档保存到 `runtime/agent_runs/`。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# 编辑 .env 后启动
.\.venv\Scripts\python.exe run.py
```

也可通过 Docker Compose 启动 MySQL 8.4。先填写 `.env` 中 MySQL 应用密码与根密码。

```powershell
docker compose up -d --wait mysql
.\.venv\Scripts\python.exe run.py
```

查看 [健康检查](http://127.0.0.1:8000/api/health)。使用 MySQL 和本地执行文档时，`sql_store` 为 `mysql`，`document_store` 为 `local`，两个存储状态均应为 `ok`。有 MongoDB 服务时，可以配置 `FOOD_MONGO_URI`，例如 `mongodb://127.0.0.1:27017`，启动对应服务后 `document_store` 会显示为 `mongodb`。

想先离线试用时，可在独立的试用目录中将 `FOOD_SQL_BACKEND` 设为 `sqlite` 并清空 `FOOD_MONGO_URI`。程序会创建 `runtime/food.sqlite3`，并导入同一份种子菜库。图片保存在 `runtime/images/`。

`GET /api/plans/{plan_id}/trace` 使用登录后的 Bearer Token 读取当前用户的执行文档。文档待同步时返回 202，文档存储暂不可用时返回 503。

### 可选的 DeepSeek 在线解析

本地中文解析支持减脂、增肌、全素、蛋奶素、过敏与忌口、指定餐次的食材和口味偏好，以及全天能量和三种宏量营养素的数值要求。少油按配方中的添加油排序。「想吃点容易消化的」作为日常餐食偏好，优先考虑菜库里明确标注的软口感菜品及清淡少油搭配。软口感是菜谱属性。全天数量写成「至少 90 克」「不超过 1800 大卡」或「1600 到 1800 大卡」时，会作为约束。「1800 大卡左右」使用 ±5% 的范围。

要处理更多自然表达，在 [DeepSeek 开放平台](https://platform.deepseek.com/) 创建 API 密钥，然后在自己已有的 `.env` 中添加以下一行。程序已设置官方 API 地址和 `deepseek-flash` 模型。

```dotenv
FOOD_DEEPSEEK_API_KEY=填写你的DeepSeek密钥
```

DeepSeek 官方 API 按输入和输出 Token 用量从账户余额扣费。留空时使用本地中文解析。查看 [DeepSeek 官方定价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)。

重启后，点击「生成三餐方案」时，项目将原话、编号后的片段、食材词表和可用菜品发送给 DeepSeek。每份有文字需求的规划最多请求一次。模型按编号返回规划条件、背景或待确认项。后端逐段校验，遇到遗漏、重复编号或无效字段时使用本地可核实的条件；仍无法核对的硬性要求会提示确认。空白需求按画像规划。

条件中的严格上下限用于筛选。「大约 500 千卡」作为近似目标参与排序，「必须低于 500 千卡」作为上限。「尽量避免」按偏好排序，食材过敏、明确不吃和画像忌口作为硬性条件。菜品选出后，后端用实际配方、份量和营养数据再次核对，复核通过的方案才保存。

结果里的「查看原话如何处理」显示各段输入和处理来源。「核对每项需求」显示硬性条件与可核对偏好的实际结果。方案及其复核结果会保存在规划历史，原有历史方案仍可读取。

在 [健康检查](http://127.0.0.1:8000/api/health) 中，`deepseek_configured` 为 `true` 表示程序已读取到密钥。生成结果会显示「DeepSeek 在线解析」「DeepSeek 与本地校验」或本地解析。`.env` 是项目实际读取的配置文件，`.env.example` 用作模板。

例如输入「早餐必须喝粥，午餐鸡胸肉或牛肉任选一种，晚餐不超过 500 大卡，全天蛋白质至少 80 克」。早餐会筛选粥类，午餐必须至少含一种指定食材，晚餐份量受能量上限约束，最后还要核对全天蛋白质。图片和记录继续使用数据库中的真实菜品 ID。

规划器接受全天或单餐的营养区间、食材忌口与必选项、具体菜品和已记录的做法、口味、份量和近期少重复等偏好。「尽量便宜」可以生成方案，但会提示菜库缺少价格数据。「全部必须在 25 元以内」需要价格数据，程序会暂停生成并明确指出该条件。多天计划和每餐多道菜超出当前一日三餐、每餐一道组合配方的范围。价格、烹饪时间、钠、添加糖、纤维和临床目标也需要补充对应的数据或功能。

「晚餐少吃点」会降低晚餐在全天中的能量分配目标，其他餐次分担余下的能量。结果会列出晚餐的偏好目标和实际能量。明确指定某餐口味时，搭配理由会单独说明该餐的口味是否符合。

例如输入「我最近肚子不舒服，想吃点容易消化的」，Agent 会以软口感、清淡和少油作为日常餐食偏好。选菜结果仍要满足勾选和画像中的忌口。

「我最近没精神，想吃点能让我补充能量活力满满的」会按日常均衡三餐处理。沿用画像能量目标和已输入的营养范围，也会筛除忌口食材。

协议参考 [DeepSeek JSON 输出文档](https://api-docs.deepseek.com/zh-cn/guides/json_mode/)。

### 菜库如何随 GitHub 仓库分发

`backend/seed.py` 保留原来的 21 道菜和 31 种食材。`backend/seed_expansion.py` 增加 63 道菜和 40 种食材，包含多组食材互不重叠的植物三餐，以及软粥、蒸蛋、炖羹、软饭和早餐面条。每次启动按名称补齐内置菜和配方。数据库里已有的同名数据、账号、图片、饮食记录和历史方案保留。

提交源码和 `.env.example` 即可分发内置菜库。别人克隆仓库、配置自己的数据库并运行 `run.py` 时，程序会自动写入同样的菜库。`.env` 与 `runtime/` 已列入 Git 忽略项。本地管理员手动录入的自定义菜属于本地业务数据，团队共同需要的内置菜可通过种子数据文件维护。

## 从旧版迁移

只有需要把实际业务数据从 SQLite 迁移到 MySQL 时，才需要此脚本。先配置一个空的 MySQL 目标库，再在首次启动应用前执行下列命令。

```powershell
.\.venv\Scripts\python.exe scripts/migrate_to_mysql.py
# 旧方案保存在 MongoDB 的 plans 集合时
.\.venv\Scripts\python.exe scripts/migrate_to_mysql.py --legacy-mongo
```

迁移脚本只读旧数据，保留用户、食材、菜品、记录和方案 ID，按原始就餐记录重建汇总。关系数据在同一事务内导入。非空目标库会提示换用空库。旧登录会话不导入，需要重新登录。图片继续使用原有目录。迁移生成的待同步文档在应用启动后也会自动补写。

## 验证与课程对照

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
# 先另开终端启动 python run.py
python scripts/benchmark.py --requests 100 --workers 4
```

默认集成测试使用隔离的 SQLite 和本地文档数据。覆盖自然语言条件、密集忌口、无解处理、旧库增量补菜、模拟模型调用、规划和文档归属、记录统计、分页、角色权限、图片缩放和文档同步重试。

`tests/test_request_chain.py` 使用不同问法和模拟模型响应，覆盖餐次、硬性忌口遗漏、重复编号、无效字段、近似目标、缺数据和方案复核。该测试使用模拟调用。

连接 MySQL 测试时，提前创建专用 MySQL 测试库并授予应用账号权限，将环境变量 `FOOD_TEST_MYSQL_DATABASE` 设置为该库名。测试库名必须以 `food_sequence_test_` 开头，每个测试会清空该测试库中的业务表。若同时配置了 MongoDB，执行文档也使用这个测试库名。

简易 HTTP 性能脚本输出成功吞吐、错误数、P50 和 P95，测试菜库分页和近 7 天统计。正式大样本容量测试留给后续迭代。

| 课件补充项 | 原型进度 |
| --- | --- |
| 非 CRUD 核心业务、前后端分离、REST | 已实现 Agent、营养目标计算和约束搜索，前端通过 HTTP JSON 接口调用 |
| 角色权限、分页、多对多 | 已实现普通成员／管理员、按账号隔离业务数据、菜库和历史分页、配方关联表 |
| 图片、汇总统计与交叉分析 | 已实现管理端图片上传、校验、缩放与重编码，以及近 7 天日期 × 餐次统计 |
| 关系库与 NoSQL | 支持 MySQL 保存业务结果，Agent 文档可保存到本地或 MongoDB |
| 手写 SQL、触发器、数据库函数与存储过程 | MySQL 已使用手写 SQL、视图和触发器；自定义数据库函数、存储过程待后续实现 |
| 分库分表、每分表 10 万条数据与性能测试 | 有小样本 HTTP 基线脚本；分库分表、大样本造数和正式压测待做 |
| 国产数据库与操作系统 | 课件为建议项；本版使用 Windows、MySQL 和 MongoDB |
| 敏捷协作、成员独立提交、远程仓库 | 实施时可按「画像与权限」「菜库与图片」「Agent 与规划」「记录与统计」切成纵向任务，每人负责对应前端、服务、数据库和文档，通过真实提交保留过程记录 |
