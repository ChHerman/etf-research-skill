# {{name}}（{{ticker}}）ETF研究报告

- **数据截止日**：{{date}}
- **市价**：{{price}} {{currency}}（约 {{price_cny}} CNY）
- **数据与穿透估值置信度**：{{confidence}}
- **一句话判断**：先判断这是否为优质低摩擦ETF，再判断当前价格是否提供安全边际。

## AI研究与数据可信度

{{warnings}}

{{update_section}}

## 第一步：产品与指数机制

| 项目 | 结果 |
|---|---|
| 管理人 | {{issuer}} |
| 跟踪基准 | {{benchmark}} |
| ETF类别 | {{category}} |
| 综合费率 | {{expense_ratio}} |
| AUM | {{aum}} |
| 复制方法 | {{replication}} |
| 指数方法透明 | {{methodology_transparent}} |

> 博格式追问：它是否用最低的可控成本，稳定、透明地提供了目标暴露？

## 第二步：持仓穿透与集中度

- 持仓数：{{holdings_count}}
- 前十集中度：{{top10_weight}}
- 可用基本面覆盖率：{{coverage}}

| 代码 | 名称 | 权重 |
|---|---|---:|
{{holdings_rows}}

## 第三步：底层质量、成长与股息

| 指标 | 穿透结果 |
|---|---:|
| 聚合PE | {{aggregate_pe}} |
| 聚合PB | {{aggregate_pb}} |
| 自由现金流收益率 | {{fcf_yield}} |
| 盈利增长 | {{earnings_growth}} |
| 收入增长 | {{revenue_growth}} |
| ROE | {{roe}} |
| ROIC | {{roic}} |
| 股息率 | {{dividend_yield}} |

> 巴菲特/芒格式追问：如果不看ETF名字，你愿意以当前价格整体拥有这组生意吗？

## 第四步：估值、安全边际与预期回报

| 情景 | 盈利增长贡献 | 估值变化贡献 | 净股息减成本 | 本币五年预期年化 | 人民币五年预期年化 | 安全边际 |
|---|---:|---:|---:|---:|---:|---:|
{{scenario_rows}}

- 公允价值区间：{{fair_value_low}}–{{fair_value_high}} {{currency}}（约 {{fair_value_low_cny}}–{{fair_value_high_cny}} CNY）
- 人民币回报仅在情景明确提供年度汇率变化假设时计算；不得默认汇率不变。

## 第五步：成本、跟踪与流动性

| 指标 | 结果 |
|---|---:|
| 买卖价差 | {{spread}} |
| 折/溢价 | {{premium}} |
| 年化跟踪误差 | {{tracking_error}} |
| 年化波动 | {{volatility}} |
| 最大回撤 | {{drawdown}} |

## 第六步：逆向思考与风险

- 指数规则是否在高价纳入赢家、低价删除输家？
- 集中度、因子暴露或行业盈利周期是否被ETF名称掩盖？
- 费率、跟踪差异、折溢价、税务和汇率是否会吃掉理论回报？
- 哪一个可观察信号会证明底层论文已失效？

## 第七步：加权评分

| 维度 | 权重 | 得分 |
|---|---:|---:|
{{score_rows}}
| **总分** | **100%** | **{{total_score}}** |

## 第八步：行动价格带与买入Checklist

- **行动**：{{action_label}}
- **独立参考仓位**：{{position_range}}（不构成个人组合适配分析）
- **原因**：{{action_reason}}
- **试探建仓价格上限**：{{trial_max_local}} {{currency}}（约 {{trial_max_cny}} CNY）
- **逐步加仓价格上限**：{{accumulate_max_local}} {{currency}}（约 {{accumulate_max_cny}} CNY）

- [ ] 是否理解并认同指数规则？
- [ ] 指数和基金是否透明、低成本且跟踪稳定？
- [ ] 底层盈利、成长、现金流和股息是否可持续？
- [ ] 基准预期年化是否至少10%？
- [ ] 建仓安全边际是否至少20%，加仓是否超过30%？
- [ ] 最强反对论点是否已被证据回应？

## 我可能错在哪里

{{wrong_items}}

## 数据来源与审计记录

{{sources}}

### 关键字段冲突

{{conflicts}}
