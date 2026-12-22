"""Curated default Controlled Faceted Taxonomy seed (Library Science + modern tech/knowledge domains)."""

from __future__ import annotations

from zhihu_kb.models.taxonomy import DomainSpec, SubdomainSpec, TaxonomySchema


def build_default_taxonomy(min_cluster_size: int = 3) -> TaxonomySchema:
    """Create a well-balanced 10-domain controlled taxonomy ready for immediate use or editing."""
    domains = [
        DomainSpec(
            id="ai-ml",
            name="人工智能与机器学习",
            description="大模型、深度学习、强化学习、AI 工程应用与算法研究",
            subdomains=[
                SubdomainSpec(
                    id="llm-agent",
                    name="大模型与 Agent",
                    description="LLM 原理、Prompt/RAG、Agent 架构、推理与对齐",
                    canonical_tags=["LLM", "Agent", "RAG", "Prompt工程", "Transformer", "模型微调", "AI应用"],
                ),
                SubdomainSpec(
                    id="dl-theory",
                    name="深度学习与基础算法",
                    description="神经网络、CV/NLP/多模态、强化学习、训练优化",
                    canonical_tags=["深度学习", "强化学习", "多模态", "计算机视觉", "模型训练", "机器学习"],
                ),
                SubdomainSpec(
                    id="ai-infra",
                    name="AI 基础设施与算力",
                    description="GPU/CUDA、推理加速、分布式训练、量化部署",
                    canonical_tags=["推理优化", "CUDA", "分布式训练", "算力芯片", "量化部署"],
                ),
                SubdomainSpec(
                    id="ai-industry",
                    name="AI 行业趋势与产品",
                    description="AI 商业化、开源生态、行业格局与技术演进",
                    canonical_tags=["AI行业", "开源模型", "AI产品", "技术趋势"],
                ),
            ],
        ),
        DomainSpec(
            id="cs-engineering",
            name="计算机与软件工程",
            description="计算机基础、系统架构、编程语言、工程实践与工具链",
            subdomains=[
                SubdomainSpec(
                    id="cs-fundamentals",
                    name="计算机基础与底层系统",
                    description="操作系统、计算机网络、编译原理、数据结构与算法",
                    canonical_tags=["操作系统", "计算机网络", "数据结构与算法", "Linux", "编译原理", "体系结构"],
                ),
                SubdomainSpec(
                    id="architecture-backend",
                    name="系统架构与后端工程",
                    description="分布式系统、数据库、高并发、微服务与工程质量",
                    canonical_tags=["系统架构", "分布式系统", "数据库", "高并发", "后端开发", "性能优化"],
                ),
                SubdomainSpec(
                    id="frontend-client",
                    name="前端、客户端与交互",
                    description="Web 前端、移动端、图形学与 UI/UX 工程",
                    canonical_tags=["前端开发", "UI设计", "客户端开发", "图形学", "Web技术"],
                ),
                SubdomainSpec(
                    id="languages-tools",
                    name="编程语言与效率工具",
                    description="Python/C++/Rust/Go、Git、自动化脚本与研发效能",
                    canonical_tags=["Python", "C++", "Rust", "开源工具", "软件工程", "开发效率"],
                ),
            ],
        ),
        DomainSpec(
            id="finance-econ",
            name="金融、投资与经济",
            description="宏观经济、资产配置、证券投资、量化与行业财报",
            subdomains=[
                SubdomainSpec(
                    id="macro-econ",
                    name="宏观经济与周期",
                    description="货币政策、财政周期、国际贸易与宏观趋势",
                    canonical_tags=["宏观经济", "经济周期", "货币政策", "通货膨胀", "全球经济"],
                ),
                SubdomainSpec(
                    id="investing-assets",
                    name="投资理财与资产配置",
                    description="股票、基金、债券、估值方法、风险管理与个人理财",
                    canonical_tags=["价值投资", "资产配置", "股市分析", "基金理财", "财务分析", "风险控制"],
                ),
                SubdomainSpec(
                    id="quant-fintech",
                    name="量化金融与金融工程",
                    description="量化策略、衍生品、金融数学与风控建模",
                    canonical_tags=["量化交易", "金融工程", "衍生品", "行业研究"],
                ),
            ],
        ),
        DomainSpec(
            id="business-career",
            name="商业、职场与职业发展",
            description="商业模式、企业管理、产品方法论、求职升学与职场经验",
            subdomains=[
                SubdomainSpec(
                    id="business-models",
                    name="商业模式与创业分析",
                    description="盈利逻辑、渠道运营、定价策略、中小生意与行业剖析",
                    canonical_tags=["商业模式", "创业复盘", "行业洞察", "运营增长", "消费零售"],
                ),
                SubdomainSpec(
                    id="product-org",
                    name="产品思维与组织管理",
                    description="产品设计、项目管理、团队协作、企业文化与战略决策",
                    canonical_tags=["产品设计", "团队管理", "战略思考", "组织行为"],
                ),
                SubdomainSpec(
                    id="career-job",
                    name="求职面试与职场成长",
                    description="简历面试、职业规划、薪资谈判、职场沟通与晋升",
                    canonical_tags=["求职面试", "职业规划", "职场经验", "薪资谈判", "技术管理"],
                ),
                SubdomainSpec(
                    id="academia-grad",
                    name="科研、考研与升学深造",
                    description="硕博申请、论文写作、导师选择、学术路径与留学",
                    canonical_tags=["读研读博", "论文写作", "科研方法", "考研留学", "学术规划"],
                ),
            ],
        ),
        DomainSpec(
            id="thinking-learning",
            name="思维方法与认知成长",
            description="学习方法、知识管理、逻辑思维、心理学与个人效能",
            subdomains=[
                SubdomainSpec(
                    id="learning-km",
                    name="学习方法与知识管理",
                    description="高效阅读、笔记体系、英语/外语学习、技能刻意练习",
                    canonical_tags=["学习方法", "知识管理", "阅读写作", "英语学习", "信息检索"],
                ),
                SubdomainSpec(
                    id="mental-models",
                    name="思维模型与决策分析",
                    description="系统思维、博弈论、批判性思考、概率决策与逻辑",
                    canonical_tags=["思维模型", "决策方法", "系统思维", "博弈论", "逻辑分析"],
                ),
                SubdomainSpec(
                    id="psychology-self",
                    name="心理认知与情绪管理",
                    description="认知偏差、习惯养成、精力管理、人际沟通与自我成长",
                    canonical_tags=["心理学", "自我管理", "人际沟通", "认知偏差", "拖延克服"],
                ),
            ],
        ),
        DomainSpec(
            id="science-math",
            name="自然科学与数学",
            description="数学直觉、物理化学、生物医学与硬核工程科学",
            subdomains=[
                SubdomainSpec(
                    id="math-stats",
                    name="数学、概率与统计",
                    description="线性代数、微积分、信息论、概率统计与直观推导",
                    canonical_tags=["数学直觉", "概率统计", "线性代数", "信息论", "优化理论"],
                ),
                SubdomainSpec(
                    id="physics-eng",
                    name="物理、硬件与硬科技",
                    description="物理学原理、半导体芯片、航空航天、能源与制造",
                    canonical_tags=["物理科普", "芯片半导体", "新能源", "航空航天", "工程技术"],
                ),
                SubdomainSpec(
                    id="bio-med",
                    name="生命科学与医学科普",
                    description="生物演化、神经科学、循证医学与前沿生物技术",
                    canonical_tags=["神经科学", "医学科普", "生物技术"],
                ),
            ],
        ),
        DomainSpec(
            id="society-history",
            name="社会、历史与公共观察",
            description="历史事件、地缘政治、社会结构、法律制度与时代变迁",
            subdomains=[
                SubdomainSpec(
                    id="history-world",
                    name="历史脉络与人物评述",
                    description="中外历史、近代史、历史案例复盘与史观讨论",
                    canonical_tags=["中国历史", "世界历史", "近代史", "人物传记", "历史复盘"],
                ),
                SubdomainSpec(
                    id="geopolitics-intl",
                    name="国际关系与地缘观察",
                    description="大国博弈、区域局势、跨国比较与全球化",
                    canonical_tags=["国际关系", "地缘政治", "大国博弈", "海外观察"],
                ),
                SubdomainSpec(
                    id="society-law",
                    name="社会现象与制度分析",
                    description="人口阶层、教育医疗、城市发展、法律常识与舆论观察",
                    canonical_tags=["社会观察", "教育观察", "法律常识", "城市房产", "人口趋势"],
                ),
            ],
        ),
        DomainSpec(
            id="culture-media",
            name="人文、艺术与影视书评",
            description="电影剧集、文学阅读、游戏设计、哲学思想与美学评论",
            subdomains=[
                SubdomainSpec(
                    id="film-literature",
                    name="影视、文学与作品评论",
                    description="电影深度解析、小说书评、叙事结构与文化现象",
                    canonical_tags=["影视评论", "书单推荐", "文学解读", "文化批评"],
                ),
                SubdomainSpec(
                    id="philosophy-design",
                    name="哲学、审美与设计表达",
                    description="哲学思辨、审美素养、摄影音乐、游戏设计与创意",
                    canonical_tags=["哲学思考", "审美设计", "游戏文化", "音乐艺术"],
                ),
            ],
        ),
        DomainSpec(
            id="health-fitness",
            name="健康、健身与运动科学",
            description="力量训练、减脂塑形、营养饮食、睡眠与体态康复",
            subdomains=[
                SubdomainSpec(
                    id="workout-training",
                    name="健身训练与体能提升",
                    description="增肌减脂、训练计划、动作标准、跑步与运动表现",
                    canonical_tags=["力量训练", "减脂塑形", "运动科学", "体态康复"],
                ),
                SubdomainSpec(
                    id="nutrition-wellness",
                    name="营养饮食与日常健康",
                    description="膳食搭配、睡眠作息、护肤护眼与常见健康科普",
                    canonical_tags=["营养饮食", "睡眠健康", "日常保健"],
                ),
            ],
        ),
        DomainSpec(
            id="lifestyle-practical",
            name="生活方式、审美穿搭与实用指南",
            description="个人形象穿搭、数码家电选购、旅行美食与居家生活",
            subdomains=[
                SubdomainSpec(
                    id="fashion-grooming",
                    name="穿搭审美与个人形象",
                    description="服装搭配、版型面料、品牌选购与个人风格塑造",
                    canonical_tags=["穿搭指南", "个人形象", "面料版型", "好物推荐"],
                ),
                SubdomainSpec(
                    id="tech-gear-life",
                    name="数码选购与生活百科",
                    description="电脑手机硬件、居家效率、旅行攻略、烹饪美食与避坑指南",
                    canonical_tags=["数码硬件", "生活技巧", "美食烹饪", "旅行攻略", "消费避坑"],
                ),
            ],
        ),
    ]

    synonyms = {
        "大语言模型": "LLM",
        "大模型": "LLM",
        "gpt": "LLM",
        "chatgpt": "LLM",
        "deepseek": "LLM",
        "智能体": "Agent",
        "ai agent": "Agent",
        "提示词": "Prompt工程",
        "prompt": "Prompt工程",
        "检索增强生成": "RAG",
        "人工智能": "AI行业",
        "aigc": "AI应用",
        "cv": "计算机视觉",
        "rl": "强化学习",
        "算法": "数据结构与算法",
        "os": "操作系统",
        "网络协议": "计算机网络",
        "db": "数据库",
        "mysql": "数据库",
        "sql": "数据库",
        "面试": "求职面试",
        "秋招": "求职面试",
        "春招": "求职面试",
        "找工作": "求职面试",
        "考研": "考研留学",
        "保研": "读研读博",
        "研究生": "读研读博",
        "博士": "读研读博",
        "股票": "股市分析",
        "a股": "股市分析",
        "美股": "股市分析",
        "基金": "基金理财",
        "理财": "资产配置",
        "健身": "力量训练",
        "减脂": "减脂塑形",
        "穿搭": "穿搭指南",
        "电影": "影视评论",
        "影评": "影视评论",
        "书单": "书单推荐",
        "历史": "中国历史",
    }

    return TaxonomySchema(
        locked=True,
        min_cluster_size=min_cluster_size,
        source="default",
        domains=domains,
        synonyms=synonyms,
    )
