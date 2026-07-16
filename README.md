# ETF Value Research Skill

面向 Codex 的仓库级 ETF 与股票指数投研 Skill。它把巴菲特/芒格的质量与安全边际框架、博格/先锋的低成本与分散纪律，以及指数编制规则分析结合起来，输出中文研究报告和可审计 JSON 快照。

## 能做什么

- 研究美国、香港和中国内地上市的非杠杆股票型 ETF
- 分析股票指数的编制规则、成分集中度、行业结构和穿透估值
- 为指数筛选并推荐精确跟踪的 ETF
- 比较 2–5 只目标相近的 ETF
- 更新已有研究并检测投资论文漂移
- 计算悲观、基准、乐观三情景的五年预期回报和行动价格带

第一版不覆盖个股、个人组合配置、债券、商品、加密货币、杠杆或反向产品。

## 使用方式

Skill 位于 `.agents/skills/etf-research/`，可以通过 `$etf-research` 显式调用，也支持符合描述的隐式触发。

命令行示例：

```bash
python .agents/skills/etf-research/scripts/etf_research.py index \
  --code 931139 --market auto --report-currency CNY \
  --official-data data/overlays/indices/931139-official-20260715.json

python .agents/skills/etf-research/scripts/etf_research.py research \
  --ticker VOO --market auto --report-currency CNY \
  --official-data /path/to/VOO.json

python .agents/skills/etf-research/scripts/etf_research.py compare \
  --tickers VOO SPY IVV --report-currency CNY \
  --official-data-dir /path/to/official-overlays

python .agents/skills/etf-research/scripts/etf_research.py update \
  --ticker 931139 --instrument index --market auto \
  --official-data /path/to/931139-index-and-etfs.json

python .agents/skills/etf-research/scripts/etf_research.py validate \
  --snapshot /path/to/snapshot.json
```

运行依赖见 `.agents/skills/etf-research/scripts/requirements.txt`。建议安装到隔离环境。

## 数据纪律

- 一手来源优先：基金公司、指数公司、交易所和监管文件
- `primary`标签必须通过官方HTTPS域名角色校验，任意域名不能自我声明为一手来源
- 关键字段用第二独立来源交叉验证，超过 1% 的差异必须解释
- 负盈利成分必须进入总盈利口径，禁止简单平均成分股 PE
- 穿透覆盖率低于 60% 时最多给出“观察”，不输出精确买入价
- 指数吸引力与 ETF 实施质量分开评分
- 只有精确跟踪、已上市、非杠杆且一手证据完整的 ETF 才进入推荐排名
- ETF 正溢价超过 1% 时强制观察并取消精确价格带；“首选产品”不等于“当前可买”
- 横向比较只在基准代码或经验证的基准法律全称一致时选赢家，同类别不等于可比

## 验证

```bash
python -m unittest tests.test_etf_research
```

`data/overlays/indices/931139-official-20260715.json` 是指数分析与对应 ETF 推荐的可复现实例。生成的 `reports/` 和 `data/snapshots/` 默认不纳入版本控制。

## 重要说明

本项目是研究流程与计算工具。报告中的估值和行动区间依赖数据截止日与显式假设，使用前应重新获取最新一手资料并复核。
