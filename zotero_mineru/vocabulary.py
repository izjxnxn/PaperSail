"""Local search vocabulary. Each line is ONE concept, preferred English and Chinese first.
Keep near neighbours, quantities and ambiguous bare abbreviations in separate concepts.
"""
COMMON = """
systematic review | 系统综述 | 系统评价 | systematic literature review
meta-analysis | 荟萃分析 | meta analysis | 元分析
randomized controlled trial | 随机对照试验 | randomised controlled trial | 随机对照研究
longitudinal study | 纵向研究 | 纵贯研究
cross-sectional study | 横断面研究 | 横截面研究
case-control study | 病例对照研究
cohort study | 队列研究 | 世代研究
qualitative research | 定性研究 | 质性研究
thematic analysis | 主题分析
content analysis | 内容分析 | 内容分析法
archival research | 档案研究 | 档案研究法
historical linguistics | 历史语言学
corpus linguistics | 语料库语言学
participant observation | 参与式观察 | 参与观察
semi-structured interview | 半结构式访谈 | 半结构化访谈 | semi-structured interviews
difference-in-differences | 双重差分 | 差异中的差异 | difference in differences
instrumental variable | 工具变量 | instrumental variables
regression discontinuity design | 断点回归设计
panel data | 面板数据 | 追踪数据
confidence interval | 置信区间 | confidence intervals
logistic regression | 逻辑回归 | 逻辑斯蒂回归
sensitivity analysis | 敏感性分析 | 灵敏度分析
uncertainty quantification | 不确定性量化 | 不确定度量化
ablation study | 消融实验 | 消融试验 | ablation studies
cross-validation | 交叉验证 | cross validation
principal component analysis | 主成分分析 | 主分量分析
machine learning | 机器学习
deep learning | 深度学习
convolutional neural network | 卷积神经网络 | convolutional neural networks
natural language processing | 自然语言处理
large language model | 大语言模型 | 大型语言模型 | large language models
remote sensing | 遥感
land use | 土地利用 | land-use
climate change | 气候变化
biodiversity | 生物多样性
life cycle assessment | 生命周期评价 | 生命周期评估 | life-cycle assessment
photovoltaic module | 光伏组件 | photovoltaic modules | PV module | PV modules | 光伏模组
photovoltaic cell | 光伏电池 | solar photovoltaic cell | PV cell
hail simulation | 冰雹模拟 | 模拟冰雹
electroluminescence | 电致发光 | 电激发光
microcrack | 微裂纹 | microcracks | micro-crack | micro-cracks | 微裂缝
power loss | 功率损失 | power losses | 功率损耗
energy loss | 能量损失 | energy losses | 能量损耗
current-voltage characteristics | 伏安特性 | I-V characteristics | 电流电压特性
X-ray diffraction | X射线衍射 | XRD | X 射线衍射 | X光衍射
scanning electron microscopy | 扫描电子显微术 | 扫描电镜技术
scanning electron microscope | 扫描电子显微镜 | 扫描电镜
transmission electron microscopy | 透射电子显微术
grain size | 晶粒尺寸 | 晶粒大小 | grain sizes
microstructure | 显微组织 | 微观组织 | 显微结构
zirconia | 氧化锆 | 二氧化锆 | zirconium dioxide | ZrO2
multilayer zirconia | 多层氧化锆 | 多层二氧化锆 | multi-layer zirconia
phase composition | 相组成 | 物相组成
flexural strength | 弯曲强度 | 抗弯强度 | bending strength | 抗折强度
three-point bending | 三点弯曲 | 三点弯 | three point bending | 三点弯曲试验
four-point bending | 四点弯曲 | 四点弯 | four point bending
finite element method | 有限元法 | finite-element method | 有限单元法
finite element analysis | 有限元分析 | finite-element analysis
phase field fracture model | 相场断裂模型 | phase-field fracture model | 断裂相场模型
phase-field model | 相场模型 | phase field model
cohesive zone model | 黏聚区模型 | 内聚区模型 | 粘聚区模型
fracture energy | 断裂能
fracture toughness | 断裂韧度 | 断裂韧性
residual stress | 残余应力 | residual stresses | 残留应力
dynamic fracture | 动态断裂 | 动力断裂
crack tip | 裂纹尖端 | 裂尖 | crack tips
crack initiation | 裂纹起裂 | 裂纹萌生 | 起裂
crack propagation | 裂纹扩展 | 裂纹传播 | crack growth
crack pattern | 裂纹图案 | 裂纹形态 | crack patterns
crack | 裂纹 | cracks | 裂缝
photoelasticity | 光弹性 | 光弹性法 | photoelastic
neutral line | 中性线 | neutral lines
tempered glass | 钢化玻璃 | toughened glass
zone-tempered glass | 分区钢化玻璃 | 区域钢化玻璃 | 区回火玻璃 | zone tempered glass
laminated glass | 夹层玻璃 | 层合玻璃
laminated tempered glass | 夹层钢化玻璃 | 层合钢化玻璃
monolayer glass | 单层玻璃 | 单片玻璃
fractured glass | 破碎玻璃 | 破裂玻璃
cracked glass | 含裂纹玻璃 | 带裂纹玻璃
cohesive interlayer | 黏结夹层 | 粘结夹层
delamination | 分层失效 | 层间脱粘 | 层间脱黏
unilateral contact | 单边接触 | 单侧接触
unilateral and frictionless contact | 单边无摩擦接触 | 无摩擦单边接触
confined compression | 受限压缩 | 约束压缩
compressive stiffness | 压缩刚度 | compression stiffness
shear stiffness | 剪切刚度 | 抗剪刚度
size effect | 尺寸效应 | 尺度效应
regularization length | 正则化长度 | regularisation length
plane strain | 平面应变
plane stress | 平面应力
Bezier curves | 贝塞尔曲线 | Bezier curve | Bézier curve | Bézier curves | Bezier 曲线 | 贝赛尔曲线 | 贝兹曲线 | 贝济埃曲线 | 贝塞尔 | 贝赛尔 | Bézier | Bezier
alternating minimization | 交替最小化 | alternating minimisation | 交替极小化
block coordinate descent | 块坐标下降 | 分块坐标下降
stationary point | 驻点 | 平稳点 | stationary points
gradient mapping | 梯度映射 | gradient mappings
partial gradient mapping | 部分梯度映射 | partial gradient mappings
iteratively reweighted least squares | 迭代重加权最小二乘 | IRLS | 迭代再加权最小二乘
sublinear convergence | 次线性收敛 | 亚线性收敛
asymptotic rate | 渐近速率 | 渐近率 | 渐近收敛率 | 渐近收敛速率 | asymptotic rate of convergence | asymptotic convergence rate
nonasymptotic rate | 非渐近速率 | 非渐近率 | 非渐近收敛率 | 非渐近收敛速率 | non-asymptotic rate | nonasymptotic convergence rate | non-asymptotic convergence rate
accumulation point | 聚点 | accumulation points | cluster point
strict convexity | 严格凸性
function value | 函数值 | function values
experimental setup | 实验布置 | experimental arrangement | 试验布置 | 实验装置 | 试验装置
vectorized crack pattern | 矢量化裂纹图案 | 矢量裂纹图案 | 矢量化裂纹 | 矢量裂纹 | vectorised crack pattern
spectral density | 谱密度 | 频谱密度
algorithm box | 算法框
"""
