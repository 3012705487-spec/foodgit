# 食序 · 智能饮食规划

面向有日常饮食管理需求的用户，提供「填写画像 → 描述饮食需求 → 生成一日三餐 → 记录实际摄入 → 查看统计」的本地课程设计原型。首次启动会初始化 21 道菜品、31 种食材和两个演示账号。

## 本地运行

需要 Python 3.11+。当前工作区已配置项目专用 MySQL 和 MongoDB，连接参数保存在被 Git 忽略的 `.env`。在项目目录执行：

```powershell
powershell -NoProfile -File scripts/start_local_databases.ps1
.\.venv\Scripts\python.exe run.py
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，点击 **进入演示**。也可以用 `demo`（普通成员）或 `admin`（菜库管理员）登录，密码均为 `food-demo`。管理员可添加菜品、选择食材和用量、上传菜品图片。端口被占用时可用 `python run.py --port 8001`。

本机 MySQL 使用 `127.0.0.1:3307`，MongoDB 使用 `127.0.0.1:27018`。两个服务的数据位于 `runtime/services/`。启动脚本会复用已启动的端口。本机原有 MySQL 服务使用独立配置。更换机器时按下面的「新环境配置」准备数据库。

初次演示建议：

1. 从个人画像设置能量目标和常设忌口，例如勾选花生。
2. 在饮食规划页输入「帮我安排三餐，清淡一点，不吃虾仁」；查看三餐克数、营养范围与搭配理由。
3. 点击某道菜的「记一餐」，录入实际份数和就餐日期。在饮食记录页查看按日期和餐次汇总的能量及规划历史。
4. 尝试「蛋奶素，不吃辣」或「高蛋白，微辣」。暂不支持的句子或忌口会提示重新输入。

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
  Outbox --> Docs[(MongoDB：Agent 执行文档)]
  API --> SQL
```

| 组件 | 入口 | 作用 |
| --- | --- | --- |
| 前端 | `frontend/` | 独立页面、视图和 API 调用；开发时由后端顺带提供静态资源 |
| Agent | `backend/agent.py` | 使用可替换的中文规则解析目标、口味、蛋奶素、忌口和高蛋白需求；调用两个工具并解释结果 |
| 营养计算 | `backend/nutrition.py` | 根据年龄、体重、身高、计算用性别和活动量估算每日能量及三大宏量营养素范围 |
| 约束规划 | `backend/planner.py` | 画像忌口与临时忌口取并集，直接排除含这些食材的菜；再搜索早餐、午餐、晚餐和离散份数。优先满足营养范围，其次比较口味、近期重复、餐次分配和份量 |
| MySQL 数据库 | `backend/schema_mysql.sql`、`backend/mysql.py`、`backend/storage.py` | 保存全部业务实体，使用手写参数化 SQL、InnoDB 事务、外键、多对多关联、营养视图和记餐统计触发器 |
| MongoDB 文档库 | `backend/documents.py` | 在 `agent_runs` 集合保存自然语言需求、解析条件、营养目标、工具调用、搜索统计和解释，按方案 ID 关联 MySQL |
| 文档同步 | `backend/plan_service.py` | MySQL 同一事务保存规划与同步任务，定时重试，MongoDB 按方案 ID 幂等写入 |

MySQL 中主要数据表如下。

| 数据 | 表 |
| --- | --- |
| 账号、角色、会话 | `users`、`sessions` |
| 用户画像、忌口 | `profiles`、`profile_exclusions` |
| 菜品、食材、配方 | `dishes`、`ingredients`、`dish_ingredients` |
| 饮食记录、日餐次汇总 | `intake_records`、`intake_daily_meals` |
| 规划结果、三餐明细 | `plans`、`plan_meals` |
| 待同步的 Agent 文档 | `document_outbox` |

`plans` 保存规划摘要、营养汇总和完整 JSON 快照，`plan_meals` 保存每餐与菜品的关联、份数、克数和营养结果。规划历史和详情均从 MySQL 读取。MongoDB 暂时不可用时，已提交的规划仍可读取，待同步任务会在恢复后补写。后台每 5 秒重试一次，进程重启后也会继续。

无法在忌口下凑齐三餐时，返回缺少的餐次，不会放宽忌口。如果能凑齐三餐，但菜库没有同时满足所有营养区间的组合，页面会将结果标为「近似方案」，标出偏离的营养项。默认示例只规划一天，每餐选一个组合餐盘；近期记录用于减少重复，不推断真实缺乏的营养。

能量计算参考 [Mifflin–St Jeor 静息能量公式](https://pubmed.ncbi.nlm.nih.gov/2305711/)；宏量营养素以 [成人 AMDR](https://www.canada.ca/en/health-canada/services/food-nutrition/healthy-eating/dietary-reference-intakes/tables/reference-values-macronutrients.html) 为参考。活动量系数、目标调整、份数和区间容差是原型参数；菜品成分为演示数据。原型仅用于课程演示，不适用于临床食谱或核验食物过敏风险。

## 新环境配置

安装依赖，复制连接参数模板，再填写自己的数据库账号。程序会自动加载项目根目录的 `.env`，同名环境变量优先。MySQL 数据库需要提前创建，应用账号需要该库的建表、视图、触发器和业务读写权限。

如果使用已有的 MySQL 5.7.8+／8.x 和 MongoDB 服务，直接在 `.env` 中填写连接参数。数据库名默认均为 `food_sequence`。本版已在本机 MySQL 5.7.44、MongoDB 8.0.17 上验证。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# 编辑 .env 后启动
.\.venv\Scripts\python.exe run.py
```

也可通过 Docker Compose 启动 MySQL 8.4 和 MongoDB 8.0。填写 `.env` 中 MySQL 应用密码与根密码，MongoDB 地址使用模板中的 `mongodb://127.0.0.1:27017`。

Docker 配置供新环境使用，本机验证使用上面的本地数据库实例。Compose 中允许应用账号在项目库内初始化统计触发器。

```powershell
docker compose up -d --wait
.\.venv\Scripts\python.exe run.py
```

查看 [健康检查](http://127.0.0.1:8000/api/health)，正常状态包含 `sql_store=mysql`、`plan_store=mysql`、`document_store=mongodb`、两个数据库均为 `ok`，以及 `pending_documents=0`。

`GET /api/plans/{plan_id}/trace` 使用登录后的 Bearer Token 读取对应 MongoDB 文档。文档待同步时返回 202，MongoDB 暂不可用时返回 503。成员和管理员均按账号隔离读取权限。

SQLite 与本地文档后端保留给离线测试。测试通过显式传入配置使用它们，正常启动默认连接 MySQL 和 MongoDB。图片仍保存在 `runtime/images/`，数据库保存图片路径。

## 从旧版迁移

当前工作区的旧 SQLite 和 JSON 方案已导入新数据库。对其他旧版数据，先配置一个空的 MySQL 目标库，再在首次启动应用前执行下列命令。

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

默认集成测试使用隔离的 SQLite 和本地文档数据。已覆盖忌口叠加、无解处理、规划和文档归属、记录统计、分页、角色权限、图片缩放，以及文档写入失败后的补写。

连接真实数据库测试时，提前创建专用 MySQL 测试库并授予应用账号权限，将环境变量 `FOOD_TEST_MYSQL_DATABASE` 设置为该库名。测试库名必须以 `food_sequence_test_` 开头，每个测试会清空该测试库中的业务表，MongoDB 同样使用这个测试库名。当前工作区已执行真实 MySQL＋MongoDB 集成验证。

简易 HTTP 性能脚本输出成功吞吐、错误数、P50 和 P95，测试菜库分页和近 7 天统计。正式大样本容量测试留给后续迭代。

| 课件补充项 | 原型进度 |
| --- | --- |
| 非 CRUD 核心业务、前后端分离、REST | 已实现 Agent、营养目标计算和约束搜索，前端通过 HTTP JSON 接口调用 |
| 角色权限、分页、多对多 | 已实现普通成员／管理员、按账号隔离业务数据、菜库和历史分页、配方关联表 |
| 图片、汇总统计与交叉分析 | 已实现管理端图片上传、校验、缩放与重编码，以及近 7 天日期 × 餐次统计 |
| 关系库与 NoSQL | 已接入真实 MySQL 和 MongoDB，业务结果与 Agent 文档分别存储 |
| 手写 SQL、触发器、数据库函数与存储过程 | MySQL 已使用手写 SQL、视图和触发器；自定义数据库函数、存储过程待后续实现 |
| 分库分表、每分表 10 万条数据与性能测试 | 有小样本 HTTP 基线脚本；分库分表、大样本造数和正式压测待做 |
| 国产数据库与操作系统 | 课件为建议项；本版使用 Windows、MySQL 和 MongoDB |
| 敏捷协作、成员独立提交、远程仓库 | 实施时可按「画像与权限」「菜库与图片」「Agent 与规划」「记录与统计」切成纵向任务，每人负责对应前端、服务、数据库和文档，通过真实提交保留过程记录 |
