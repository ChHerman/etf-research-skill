# {{name}}（{{code}}）指数价值研究报告

- **数据截止日**：{{date}}
- **指数公司**：{{provider}}
- **指数点位**：{{level}} {{currency}}
- **穿透估值置信度**：{{confidence}}
- **结论分层**：先判断指数规则与底层资产是否值得长期持有，再选择成本最低、跟踪最稳的精确跟踪ETF。

## 数据可信度

{{warnings}}

{{update_section}}

## 第一步：指数目标与编制机制

| 项目 | 结果 |
|---|---|
| 样本空间 | {{universe}} |
| 选样规则 | {{selection_rules}} |
| 加权方法 | {{weighting}} |
| 调样频率 | {{rebalance}} |
| 单一成分上限 | {{constituent_cap}} |
| 年换手率 | {{turnover}} |

> Arnott式追问：规则是否会机械追高、低价剔除，或者把未经补偿的行业与风格集中包装成“被动”？

## 第二步：成分穿透与行业结构

- 样本数量：{{holdings_count}}
- 前十集中度：{{top10_weight}}
- 可用基本面覆盖率：{{coverage}}

| 代码 | 名称 | 权重 |
|---|---|---:|
{{holdings_rows}}

### 行业暴露

| 行业 | 权重 |
|---|---:|
{{sector_rows}}

### 国家/地区暴露

| 国家/地区 | 权重 |
|---|---:|
{{country_rows}}

### 行业与主题基本面

| 维度 | 判断 |
|---|---|
| 增长空间 | {{growth_runway}} |
| 渗透率与结构升级 | {{penetration}} |
| 竞争格局 | {{competitive_landscape}} |
| 供应链位置 | {{supply_chain_position}} |
| 议价能力 | {{bargaining_power}} |
| 周期性 | {{cyclicality}} |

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

## 第四步：估值与五年预期回报

| 情景 | 盈利增长贡献 | 估值变化贡献 | 净股息减ETF成本 | 本币五年预期年化 | 人民币五年预期年化 | 安全边际 |
|---|---:|---:|---:|---:|---:|---:|
{{scenario_rows}}

> 情景回报采用首选ETF的费率；若没有合格ETF或缺少明确假设，则不计算可投资回报。

## 第五步：历史风险

| 指标 | 结果 |
|---|---:|
| 年化波动率 | {{volatility}} |
| 最大回撤 | {{drawdown}} |

## 第六步：指数评分

| 维度 | 权重 | 得分 |
|---|---:|---:|
{{score_rows}}
| **总分** | **100%** | **{{total_score}}** |

## 第七步：对应ETF筛选与推荐

| 代码 | 名称 | 费率 | AUM | 跟踪误差 | 买卖价差 | 折溢价 | 产品分 | 资格 |
|---|---|---:|---:|---:|---:|---:|---:|---|
{{candidate_rows}}

- **首选实现ETF**：{{preferred_code}} {{preferred_name}}
- **选择逻辑**：{{recommendation_reason}}

> “首选ETF”只代表在精确跟踪该指数的产品中实施质量较优，不等于当前估值值得买入。

## 第八步：投资行动与ETF价格带

- **指数投资结论**：{{action_label}}
- **独立参考仓位**：{{position_range}}
- **实施ETF**：{{preferred_code}}
- **原因**：{{action_reason}}
- **试探建仓价格上限**：{{trial_max_local}} {{etf_currency}}（约 {{trial_max_cny}} CNY）
- **逐步加仓价格上限**：{{accumulate_max_local}} {{etf_currency}}（约 {{accumulate_max_cny}} CNY）

## 买入Checklist

- [ ] 是否理解指数选样、加权、调样与成分上限？
- [ ] 行业集中、估值因子和质量因子是否符合预期？
- [ ] 穿透估值覆盖率是否至少60%，一手指数资料是否完整？
- [ ] 推荐ETF是否精确跟踪该指数，且费率、跟踪和流动性合格？
- [ ] 基准预期年化是否至少10%？
- [ ] 建仓安全边际是否至少20%，加仓是否超过30%？
- [ ] 哪一项规则、盈利或产品变化会使论文失效？

## 我可能错在哪里

{{wrong_items}}

## 指数资料来源

{{sources}}

## ETF候选资料来源

{{candidate_sources}}

## 关键字段冲突

{{conflicts}}
