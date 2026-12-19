"""New-product launch workflow (Step 1-8) scanner for Howgo Dropbox directories."""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
import csv
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any
import urllib.error
import urllib.request
import zipfile

import openpyxl

from catalog.store import CatalogStore
from portal_sqlite import sqlite_session


@dataclass(frozen=True)
class LaunchProjectSpec:
    code: str
    name: str
    folder: str
    stage_group: str  # "pending" | "active"
    workbook_hint: str = ""


DEFAULT_LAUNCH_ROOT = Path(r"D:\Dropbox\Amazon\howgo\产品")

DEFAULT_LAUNCH_PROJECTS: tuple[LaunchProjectSpec, ...] = (
    LaunchProjectSpec("DHL", "双手柄牵引绳", "12. 双手柄牵引绳", "pending", "DHL.xlsx"),
    LaunchProjectSpec("SC2", "P型项圈粗", "20. P型项圈粗", "pending", "SC2.xlsx"),
    LaunchProjectSpec("DHL2", "双手柄牵引绳 防污", "21. 双手柄牵引绳 防污", "pending", ""),
    LaunchProjectSpec("VHAN1", "胸背1", "16. 胸背1", "active", "VHAN1.xlsx"),
    LaunchProjectSpec("VHAN2", "胸背2", "17. 胸背2", "active", "VHAN2.xlsx"),
    LaunchProjectSpec("SC", "P型项圈", "15. P型项圈", "active", "SC.xlsx"),
)

_CACHE_LOCK = threading.Lock()
_CACHE_DATA: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SEC = 60.0

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_PREVIEW_SHEETS = {"SKU", "标题和亮点", "标题亮点", "标题", "五点", "长描述", "ST"}
_IGNORED_SCAN_DIRS = {"运营规范", "产品目录", "领星文档", "素材", "模板", "归档"}

DEFAULT_LAUNCH_DB = Path(__file__).resolve().parent.parent / ".portal-runtime" / "launch_workflow.sqlite3"
ALLOWED_MODES = {"new_launch", "optimize_existing"}
ALLOWED_STEP_STATUSES = {"pending", "in_progress", "approved", "needs_revision"}

LAUNCH_STEP_DEFS: tuple[dict[str, Any], ...] = (
    {
        "id": "step1",
        "code": "Step 1",
        "title": "基础信息与产品图片",
        "short_title": "基础信息与图片",
        "owner_role": "用户确认实物/供应商/账册事实，执行人核对运营表并整理缺口",
        "handoff": "新品资料表、SKU 主表、图片清单与待确认项",
        "sheets": [
            {"sheet": "上新资料表", "op": "读取 / 新增 / 更新", "desc": "置于 SKU 之前，37 项产品事实与成本口径，确认后自动回填"},
            {"sheet": "SKU", "op": "读取 / 新增 / 更新", "desc": "26 列标准 SKU 主表，核对 MSKU、品名、变体、尺寸重量、包装与成本"},
        ],
        "guide_points": [
            "读取最新运营表、实物规格、供应商资料与实拍图，记录来源与日期。",
            "确认每个可售变体/颜色均有实物主图（必填），并尽量备齐场景/使用/细节实拍素材与视频。",
            "按站点、品类与履约方式反查 Step 6 建品与领星建品字段缺口（GTIN/豁免、报关名、质检方式）。",
        ],
        "checklist": [
            {"key": "msku_mapped", "label": "MSKU 与变体属性一一对应，无重复或错配"},
            {"key": "main_pics_ready", "label": "每个可售变体/颜色均已提供实物主图"},
            {"key": "cost_spec_units", "label": "尺寸、重量、采购与头程口径均标注单位与来源"},
        ],
        "recommended_skills": ["1688-product-detail-scraper", "alibaba-supplier-evaluation"],
        "prompt_focus": "核对 Step 1 产品资料清单、SKU 主表字段完整性与主图/实拍素材缺口。",
        "iterative": False,
        "phase_id": "phase1",
        "phase_name": "一、准备与市场调研",
        "plain_goal": "把产品的规格、成本、变体和实物主图整理齐全，打好后续所有步骤的数据底稿。",
        "inputs_needed": "实物规格、供应商报价、实物主图",
    },
    {
        "id": "step2",
        "code": "Step 2",
        "title": "竞品 ASIN 与相似度",
        "short_title": "竞品分析",
        "owner_role": "执行人建竞品清单并核实图片参数，用户确认主要购买需求与分层",
        "handoff": "运营表「竞品」工作表（13 列）、竞品分类、需求分组与覆盖缺口",
        "sheets": [
            {"sheet": "SKU", "op": "读取", "desc": "读取本品规格、变体与已确认价格用于竞品对比"},
            {"sheet": "竞品", "op": "读取 / 新增 / 更新", "desc": "13 列含首列内嵌主图、ASIN 超链接、前台实时抓取标题与 Highlights、来源（人工/AI）"},
        ],
        "guide_points": [
            "同一父 ASIN 按 4 级优先顺序只保留 1 个代表子 ASIN，杜绝重复。",
            "标题与 Item Highlights 必须从目标站点前端实时抓取，严禁拿长标题硬拆充当 Highlights。",
            "首列主图以单元格内嵌图形式写入，ASIN 添加商品页超链接，中文对比结论填在「相似点与定位」。",
        ],
        "checklist": [
            {"key": "parent_dedup", "label": "已按父 ASIN 去重并核验代表子体结构"},
            {"key": "live_highlights", "label": "标题与 Highlights 为目标站点前台原文"},
            {"key": "demand_groups", "label": "已划分直接竞品/替代方案，并标出需求覆盖缺口"},
        ],
        "recommended_skills": ["amazon-market-research", "amazon-product-scraper", "amazon-stylesnap-research"],
        "prompt_focus": "梳理 Step 2 竞品分层、父 ASIN 去重、代表子体挑选与需求覆盖缺口。",
        "iterative": False,
        "phase_id": "phase1",
        "phase_name": "一、准备与市场调研",
        "plain_goal": "找出同类型主力竞品并核对前台卖点与价格带，搞清楚对手怎么卖、我们差异在哪。",
        "inputs_needed": "本品核心特征与目标价格带",
    },
    {
        "id": "step3",
        "code": "Step 3",
        "title": "投放词、否定词与补查",
        "short_title": "关键词与否词",
        "owner_role": "执行人维护关键词库与竞品定向候选，用户确认重叠词归属与投放项",
        "handoff": "「关键词」表、「否词」表（一词一行）、竞品表第 14 列「PAT投放策略」",
        "sheets": [
            {"sheet": "竞品", "op": "读取 / 回写第 14 列", "desc": "补查覆盖缺口后，在末列回写 PAT 投放策略（首批主力/小预算测/后期互挂/不投）"},
            {"sheet": "关键词", "op": "新增 / 更新", "desc": "按基础信息｜官方 ABA（标明周期）｜第三方工具（SIF/西柚/卖家精灵前缀）分列展示"},
            {"sheet": "否词", "op": "新增 / 更新", "desc": "一词一行（否词、分类、匹配方式、状态、添加日期、原因）便于整列复制"},
        ],
        "guide_points": [
            "遵循 SIF / 西柚双源交叉 → 单源承接 → 三级降级链路（ABA/POE/SP 建议词 → 卖家精灵等 → 搜索联想兜底）。",
            "禁止跨口径混用不同工具指标，缺失数据留空或标「待实测」。",
            "否词回查是否误伤核心主词，明确首批精准投放、小预算测试与暂缓词。",
        ],
        "checklist": [
            {"key": "aba_period", "label": "官方 ABA 统计周期（周/月）明确，第三方指标带来源前缀"},
            {"key": "neg_one_per_row", "label": "否词表已按一词一行整理并核对无误伤主词"},
            {"key": "pat_written", "label": "竞品表已回写第 14 列 PAT 投放策略"},
        ],
        "recommended_skills": ["amazon-keyword-research", "amazon-sif-keyword-research", "amazon-sellersprite-keyword-research"],
        "prompt_focus": "评估 Step 3 词库分层、ABA 与第三方工具口径、否词清单及 PAT 竞品定向策略。",
        "iterative": False,
        "phase_id": "phase1",
        "phase_name": "一、准备与市场调研",
        "plain_goal": "整理买家会搜的核心关键词、需要屏蔽的否词，以及后续广告定向的竞品清单。",
        "inputs_needed": "竞品清单、核心种子词与词库数据源",
    },
    {
        "id": "step4",
        "code": "Step 4",
        "title": "产品优化与定价方案",
        "short_title": "优化与定价",
        "owner_role": "执行人测算价格与利润，用户确认产品方案、售价及利润底线",
        "handoff": "已确认售价（底线/启动/常规价）、利润测算与可写卖点边界",
        "sheets": [
            {"sheet": "竞品", "op": "读取", "desc": "读取竞品价格带、分层与差评痛点作为定价参照"},
            {"sheet": "SKU", "op": "读取 / 更新", "desc": "核对采购、头程、FBA 尾程、佣金与毛利，回填确认售价与优惠"},
        ],
        "guide_points": [
            "按目标站点、币种与实际履约方式（FBA/FBM）核对包装尺寸、重量与费用档位。",
            "反推底线价并给出启动价与常规价，测算广告前单件利润与毛利率。",
            "结合 Step 3 成交成本明确可承受获客成本与目标 ACOS，输出可写卖点边界。",
        ],
        "checklist": [
            {"key": "fees_verified", "label": "采购、头程、FBA 费率档与平台佣金已核对"},
            {"key": "price_tiers", "label": "已确认底线价、启动价与常规价及促销影响"},
            {"key": "claims_boundary", "label": "卖点证据与禁止夸大宣称边界已交给 Step 5"},
        ],
        "recommended_skills": ["amazon-market-research", "sealeap-amazon-acos-diagnostics"],
        "prompt_focus": "讨论并测算 Step 4 定价梯度、毛利底线、目标 ACOS 与产品差异化卖点边界。",
        "iterative": True,
        "phase_id": "phase2",
        "phase_name": "二、定价与文案打磨",
        "plain_goal": "算清采购、头程、FBA 与佣金成本，定出保底价、启动价、常规价和可写卖点边界。",
        "inputs_needed": "产品成本、包装尺寸与竞品价格带",
    },
    {
        "id": "step5",
        "code": "Step 5",
        "title": "Listing 文案",
        "short_title": "Listing 文案",
        "owner_role": "执行人起草并核对字符/字节与合规，用户多轮打磨并确定最终定稿",
        "handoff": "按 MSKU 展开的「标题和亮点」「五点」「长描述」「ST」定稿",
        "sheets": [
            {"sheet": "标题和亮点", "op": "新增 / 更新", "desc": "按 MSKU 一行写入 ASIN、MSKU、品名、颜色、尺寸、标题/LEN、亮点/LEN"},
            {"sheet": "五点", "op": "新增 / 更新", "desc": "按 MSKU 一行写入五点及各自字符数，每条聚焦一个独立购买理由"},
            {"sheet": "长描述", "op": "新增 / 更新", "desc": "补充选型、使用场景与包装清单"},
            {"sheet": "ST", "op": "新增 / 更新", "desc": "Search Terms 去重并按目标站点字节上限核验"},
        ],
        "guide_points": [
            "先写代表稿并排审变体差异，再按「标题 → Item Highlights → 五点 → 长描述 → ST」确认。",
            "可通过下方多轮聊天反复修改各部分文案，记录 v1/v2/v3 迭代，确定最终定稿后写入运营表。",
            "完成后运营表顺序整理为：SKU → 标题和亮点 → 五点 → 长描述 → ST → 竞品 → 关键词 → 否词。",
        ],
        "checklist": [
            {"key": "ip_checked", "label": "已完成商标词、违禁词与夸大宣称合规排查"},
            {"key": "variant_accurate", "label": "多变体规格/颜色/尺寸已逐 MSKU 核对，无串稿"},
            {"key": "limits_passed", "label": "标题/Highlights/五点/ST 字符与字节数均达标并已定稿"},
        ],
        "recommended_skills": ["amazon-listing-copywriter", "apollo-amazon-listing-title-rewriter", "amazon-ip-risk-assessment"],
        "prompt_focus": "多轮打磨 Step 5 Listing 标题、Item Highlights、五点描述、长描述与后台 Search Terms，直到确认最终版。",
        "iterative": True,
        "phase_id": "phase2",
        "phase_name": "二、定价与文案打磨",
        "plain_goal": "多轮打磨商品标题、亮点、五点、长描述和后台搜索词，确定最终上架文案。",
        "inputs_needed": "已确认规格、卖点边界与关键词/否词库",
    },
    {
        "id": "step6_1",
        "code": "Step 6.1",
        "title": "Amazon 建品",
        "short_title": "Amazon 建品",
        "owner_role": "执行人准备审核表与上传稿，用户确认后提交并回读回填标识列",
        "handoff": "提交回执、目录回读及运营表各工作表中的 ASIN / FNSKU / 父 ASIN",
        "sheets": [
            {"sheet": "SKU", "op": "读取 / 更新", "desc": "建品回读后按店铺和 MSKU 回填 ASIN、FNSKU、父 ASIN"},
            {"sheet": "标题和亮点 / 五点 / 长描述 / ST", "op": "读取 / 更新", "desc": "读取定稿生成提交稿；回读后更新各表标识列"},
        ],
        "guide_points": [
            "先本地校验行数、SKU 唯一性、父子关系、必填字段、GTIN/豁免与主图链接，再正式提交。",
            "变体族需先确认父 SKU 可查，再提交子体；上传后分别验收受理、主图生效与可售状态。",
            "回读成功后逐表回填 ASIN、FNSKU 与父 ASIN。",
        ],
        "checklist": [
            {"key": "precheck_ok", "label": "本地/预览校验通过，父子关系与价格单位无误"},
            {"key": "main_img_live", "label": "目录回读 summaries.mainImage 已生效且无 18320 等报错"},
            {"key": "ids_backfilled", "label": "已将 ASIN / FNSKU / 父 ASIN 回填运营表各工作表"},
        ],
        "recommended_skills": ["sealeap-amazon-listing-optimizer"],
        "prompt_focus": "核对 Step 6.1 Amazon 建品提交稿、GTIN/豁免、父子变体提交顺序与回读回填清单。",
        "iterative": False,
        "phase_id": "phase3",
        "phase_name": "三、平台与 ERP 建品",
        "plain_goal": "把定稿资料和主图提交到亚马逊后台完成建品，拿回正式 ASIN 和 FNSKU。",
        "inputs_needed": "SKU 主表、定稿文案、主图与 GTIN/豁免",
    },
    {
        "id": "step6_2",
        "code": "Step 6.2",
        "title": "领星建品与配对",
        "short_title": "领星建品配对",
        "owner_role": "执行人生成领星导入表与审核稿，用户确认后创建并按 SKU 配对",
        "handoff": "领星导入表、产品 ID、Amazon MSKU ↔ 本地 SKU 配对回读结果",
        "sheets": [
            {"sheet": "SKU", "op": "读取 / 更新", "desc": "核对本地 SKU、成本、毛净重、报关与头程，回填领星产品 ID"},
        ],
        "guide_points": [
            "按领星当前官方模板整理本地产品表，HowGo 默认质检方式显式填「免检」（API 传 qc_method=3）。",
            "正式写入前先按 SKU 查重，确认无误后先写 1 条代表 SKU 并回读，再提交余量。",
            "按店铺与精确 MSKU 配对 Amazon Listing 与领星本地产品，并回读核验 local_sku 与 ASIN。",
        ],
        "checklist": [
            {"key": "dedup_checked", "label": "已完成领星本地 SKU 查重与品牌/分类核实"},
            {"key": "local_created", "label": "领星本地产品已创建并回读核对成本、规格与免检字段"},
            {"key": "listing_paired", "label": "已按 MSKU 完成 Listing 配对并回读确认"},
        ],
        "recommended_skills": [],
        "prompt_focus": "核对 Step 6.2 领星建品导入表字段、查重结果、头程/质检口径与 Listing 配对验收。",
        "iterative": False,
        "phase_id": "phase3",
        "phase_name": "三、平台与 ERP 建品",
        "plain_goal": "在领星 ERP 创建本地产品档案并与亚马逊 Listing 完成配对，打通库存和成本核算。",
        "inputs_needed": "Amazon 已建品 MSKU/ASIN 与报关成本资料",
    },
    {
        "id": "step7",
        "code": "Step 7",
        "title": "Listing 副图制作与同步",
        "short_title": "Listing 副图",
        "owner_role": "执行人出图质检并准备上传包，用户多轮审图确认构图与文案定稿",
        "handoff": "定稿副图套件（PT01–PT08）、总览预览图、README_素材与图位清单.md、前台复核记录",
        "sheets": [
            {"sheet": "SKU / 标题和亮点 / 五点", "op": "读取", "desc": "建立结构真值表，确保画面部件、标称重量、尺码与文案一致"},
        ],
        "guide_points": [
            "锁定统一画幅比例（默认 1:1 2000×2000 px，可选 4:5）、品牌橙 #FE5000 与 Poppins 字体体系。",
            "实拍照片与 4K 抽帧优先（原素材只读），单图聚焦一个买家问题且同部件不重复展示。",
            "可通过多轮交互调整每张图位（PT01–PT08）的文案叠字与排版，确认最终版后归档并同步。",
        ],
        "checklist": [
            {"key": "ratio_brand_ok", "label": "全套副图尺寸比例、Poppins 字体与 #FE5000 品牌色统一"},
            {"key": "truth_verified", "label": "无错版本部件、无双件重复、无文字遮挡主体或锯齿黑边"},
            {"key": "manifest_archived", "label": "总览图与 README_素材与图位清单.md 已归档并核验前台"},
        ],
        "recommended_skills": ["amazon-listing-image-designer"],
        "prompt_focus": "多轮规划与打磨 Step 7 副图图位（PT01–PT08）、叠字文案、结构真值核对与质检修正。",
        "iterative": True,
        "phase_id": "phase4",
        "phase_name": "四、视觉包装与上线",
        "plain_goal": "基于实拍素材多轮打磨 6–8 张 Listing 副图，把核心卖点、尺寸和用法讲透。",
        "inputs_needed": "实拍照片/视频素材、SKU 真值与定稿文案",
    },
    {
        "id": "step8",
        "code": "Step 8",
        "title": "高级 A+ 制作与同步",
        "short_title": "高级 A+ 页面",
        "owner_role": "执行人规划双端独立排版与 Alt Text，用户多轮审图确认版本与色调定稿",
        "handoff": "PC（1464×600）与 Mobile（1200×900）模块图、瀑布流预览图、Alt Text 与关联 ASIN 清单",
        "sheets": [
            {"sheet": "SKU / 标题和亮点 / 五点 / 长描述", "op": "读取", "desc": "核对关联子 ASIN、实际在售配色色卡与深度卖点"},
        ],
        "guide_points": [
            "确认 Premium A+ 权限与关联子 ASIN 范围，场景尽量换用未在主副图使用过的新素材/新角度。",
            "桌面端 1464×600 与移动端 1200×900 须独立排版（严禁横图硬压），保持明亮通透、去重色板与去暗灰。",
            "配齐合规 Alt Text（≤100 字符），生成双端瀑布流预览图，多轮确认定稿后提交并双端复核。",
        ],
        "checklist": [
            {"key": "dual_layout_ok", "label": "PC 1464×600 与 Mobile 1200×900 成对齐全且移动端独立重排"},
            {"key": "colors_alt_ok", "label": "色卡与在售 SKU 一致，每张图均配齐合规 Alt Text"},
            {"key": "waterfall_live", "label": "双端瀑布流预览色调统一，提交后 PC/Mobile 前台复核通过"},
        ],
        "recommended_skills": ["amazon-premium-aplus-designer", "amazon-standard-aplus-designer"],
        "prompt_focus": "多轮规划与优化 Step 8 高级 A+ 模块结构（M1–M7）、双端构图、Alt Text 与瀑布流视觉一致性。",
        "iterative": True,
        "phase_id": "phase4",
        "phase_name": "四、视觉包装与上线",
        "plain_goal": "制作桌面端与移动端独立排版的高级 A+ 页面，补齐深层卖点、色卡与品牌故事。",
        "inputs_needed": "在售子 ASIN、新场景素材与副图清单（避免重复）",
    },
)

STEP_IDS: tuple[str, ...] = tuple(s["id"] for s in LAUNCH_STEP_DEFS)
STEP_DEF_BY_ID: dict[str, dict[str, Any]] = {s["id"]: s for s in LAUNCH_STEP_DEFS}

LAUNCH_INTAKE_FIELDS: tuple[dict[str, Any], ...] = (
    {"id": "f01", "seq": 1, "group": "A 身份", "label": "产品中文名 / 英文名", "level": "必填", "hint": "", "used_in": "全部"},
    {"id": "f02", "seq": 2, "group": "A 身份", "label": "款号缩写", "level": "必填", "hint": "广告、文件命名都用它", "used_in": "全部"},
    {"id": "f03", "seq": 3, "group": "A 身份", "label": "品牌 / 站点", "level": "必填", "hint": "", "used_in": "全部"},
    {"id": "f04", "seq": 4, "group": "A 身份", "label": "产品阶段", "level": "必填", "hint": "全新 / 现成产品 / 老品", "used_in": "全部"},
    {"id": "f05", "seq": 5, "group": "B 变体", "label": "运营表路径（颜色、尺寸、MSKU、首批子体、成本、定价都从这里读）", "level": "必填", "hint": "表里要填全；首批不全上就在备注写明", "used_in": "全部"},
    {"id": "f06", "seq": 6, "group": "A 身份", "label": "上架目标日期", "level": "选填", "hint": "旺季费、费率换档会受影响", "used_in": "4、9"},
    {"id": "f07", "seq": 7, "group": "B 变体", "label": "用户需求怎么分组（如短的 / 长的）", "level": "必填", "hint": "决定竞品分组、相似度和否词，不按精确规格卡", "used_in": "2、3、4"},
    {"id": "f08", "seq": 8, "group": "B 变体", "label": "同店近似产品有哪些", "level": "必填", "hint": "避免内部抢词", "used_in": "3、9"},
    {"id": "f09", "seq": 9, "group": "B 变体", "label": "词权分工（哪些词归本品）", "level": "必填", "hint": "不确定就写“未定”", "used_in": "3、9"},
    {"id": "f10", "seq": 10, "group": "C 成本", "label": "采购价", "level": "必填", "hint": "含税/不含税、起订量", "used_in": "4"},
    {"id": "f11", "seq": 11, "group": "C 成本", "label": "重量（每个尺寸）", "level": "必填", "hint": "写明带包装/净重，实测/估计", "used_in": "4、6"},
    {"id": "f12", "seq": 12, "group": "C 成本", "label": "包装长×宽×高（每个尺寸）", "level": "必填", "hint": "写明单位（cm/in）和是否每个尺寸相同；影响 FBA 尺寸档", "used_in": "4、6"},
    {"id": "f13", "seq": 13, "group": "C 成本", "label": "常规价毛利率底线（如 ≥45%）", "level": "必填", "hint": "定价由它反推最低价", "used_in": "4、9"},
    {"id": "f14", "seq": 14, "group": "C 成本", "label": "包装能否改小或压薄", "level": "选填", "hint": "费率档边界（如厚度 ≤0.75 in 进小号标准）", "used_in": "4"},
    {"id": "f15", "seq": 15, "group": "C 成本", "label": "首批数量、到仓时间", "level": "选填", "hint": "决定冷启动预算", "used_in": "9"},
    {"id": "f16", "seq": 16, "group": "C 成本", "label": "供应商 / 1688 链接", "level": "选填", "hint": "", "used_in": "4、6"},
    {"id": "f17", "seq": 17, "group": "C 成本", "label": "箱规（每箱数、外箱尺寸重量）", "level": "选填", "hint": "建品和发货用", "used_in": "6"},
    {"id": "f18", "seq": 18, "group": "D 规格", "label": "主材质", "level": "条件必填", "hint": "", "used_in": "5、6、7、8"},
    {"id": "f19", "seq": 19, "group": "D 规格", "label": "关键配件 / 五金材质", "level": "必填", "hint": "", "used_in": "5、6"},
    {"id": "f20", "seq": 20, "group": "D 规格", "label": "主体关键规格（长/宽/厚/容量等）", "level": "条件必填", "hint": "", "used_in": "5、7、8"},
    {"id": "f21", "seq": 21, "group": "D 规格", "label": "结构要点与关键尺寸", "level": "条件必填", "hint": "", "used_in": "5、7、8"},
    {"id": "f22", "seq": 22, "group": "D 规格", "label": "内衬/辅料材质", "level": "选填", "hint": "", "used_in": "5、8"},
    {"id": "f23", "seq": 23, "group": "D 规格", "label": "产品上的印字、图形、标", "level": "必填", "hint": "", "used_in": "3、5、7"},
    {"id": "f24", "seq": 24, "group": "D 规格", "label": "包装内含物", "level": "必填", "hint": "", "used_in": "5、6"},
    {"id": "f25", "seq": 25, "group": "E 证据", "label": "拉力、开合、耐用测试", "level": "条件必填", "hint": "", "used_in": "4、5、7"},
    {"id": "f26", "seq": 26, "group": "E 证据", "label": "适用体重 / 适用对象", "level": "条件必填", "hint": "", "used_in": "5、6、8"},
    {"id": "f27", "seq": 27, "group": "E 证据", "label": "反光、防水、防污等功能", "level": "条件必填", "hint": "", "used_in": "5、7、8"},
    {"id": "f28", "seq": 28, "group": "E 证据", "label": "洗护方式", "level": "选填", "hint": "", "used_in": "5、8"},
    {"id": "f29", "seq": 29, "group": "E 证据", "label": "证书、检测报告、商标、专利", "level": "条件必填", "hint": "", "used_in": "3、5、6"},
    {"id": "f30", "seq": 30, "group": "F 图片", "label": "主图（每色至少一张，注明对应尺寸）", "level": "必填", "hint": "", "used_in": "7、8"},
    {"id": "f31", "seq": 31, "group": "F 图片", "label": "各尺寸实物图", "level": "必填", "hint": "", "used_in": "7"},
    {"id": "f32", "seq": 32, "group": "F 图片", "label": "细节、场景、使用图或视频路径", "level": "选填", "hint": "", "used_in": "7、8"},
    {"id": "f33", "seq": 33, "group": "G 竞品", "label": "竞品 ASIN", "level": "选填", "hint": "", "used_in": "2、3"},
    {"id": "f34", "seq": 34, "group": "H 建品", "label": "类目 / 浏览节点", "level": "必填", "hint": "", "used_in": "6"},
    {"id": "f35", "seq": 35, "group": "I 广告", "label": "目标 ACOS / 盈亏要求", "level": "必填", "hint": "", "used_in": "9"},
    {"id": "f36", "seq": 36, "group": "I 广告", "label": "启动价、Coupon、Vine 的意愿", "level": "必填", "hint": "", "used_in": "4、9"},
    {"id": "f37", "seq": 37, "group": "I 广告", "label": "冷启动花费上限、日预算", "level": "必填", "hint": "", "used_in": "9"},
)
LAUNCH_INTAKE_FIELD_IDS: frozenset[str] = frozenset(f["id"] for f in LAUNCH_INTAKE_FIELDS)

LAUNCH_CATEGORY_HINTS: tuple[dict[str, Any], ...] = (
    {
        "id": "pet",
        "name": "宠物用品类目",
        "keywords": ("pet", "dog", "cat", "leash", "collar", "harness", "宠物", "犬", "狗", "猫", "牵引", "项圈", "胸背"),
        "steps": {
            "step1": ["重点核对织带/绳径宽厚、五金材质（合金/不锈钢）、印字标识及适用犬型/颈围/体重范围。"],
            "step2": ["核对完整标题与主图时，注意区分宽织带 / 圆绳、插扣 / 日字扣 / 限位扣等结构差异，避免误归同结构竞品。"],
            "step3": ["同类产品注意与店铺内其他宠物款做好词权分工，避免内部抢词。"],
            "step6_1": ["Amazon 建品时犬用商品 Pet Type 默认填 Dog，并核对尺寸/体型及犬种适用属性。"],
            "step7": [
                "构图避让：核对人物与犬只头耳爪及核心五金位置，避免标题压头耳或引线偏离五金中心。",
                "去重与 4K 抽帧：背景实拍已露出扣具时勿叠加同部件白卡（杜绝双扣重复）；抽帧排除含双头扣等非本品配件的片段。",
                "尺码图（PT03）可用 0.8 in 织带等直观参照物对比；AI 兜底时严控扣具与织带不变形。",
            ],
            "step8": ["轮播/模块按部件与穿戴步骤拆解（如 P/Q 字佩戴法），多版本共用穿戴演示时标明口径（如 Pro shown）。"],
        },
    },
    {
        "id": "home_kitchen",
        "name": "家居 / 厨房用品类目",
        "keywords": ("home", "kitchen", "cook", "storage", "tableware", "cup", "mug", "bowl", "家居", "厨房", "收纳", "餐具", "厨具", "杯", "碗"),
        "steps": {
            "step1": ["重点核对食品接触级材质（如 BPA-Free / 304 不锈钢）、耐温范围、容量规格及洗碗机/微波炉适用性。"],
            "step2": ["按材质厚度、容量档位、收纳/叠放结构及单件/套装配置分组对比，避免跨规格误归直接竞品。"],
            "step6_1": ["Amazon 建品核对 Material、Capacity、Care Instructions 与食品接触合规声明。"],
            "step7": ["PT03 侧重实测尺寸、容量参照（如可容纳瓶罐/餐具数量）与收纳前后对比。"],
            "step8": ["A+ 侧重材质剖面、清洁保养说明与多场景台面实拍，避免与主副图场景重复。"],
        },
    },
    {
        "id": "outdoor_sports",
        "name": "户外 / 运动装备类目",
        "keywords": ("outdoor", "sport", "camp", "hike", "bike", "fitness", "gear", "户外", "运动", "露营", "徒步", "骑行", "健身"),
        "steps": {
            "step1": ["重点核对承重测试、防水等级（如 IPX4/IPX6）、防滑/反光性能证据及适用人群/尺码对照。"],
            "step2": ["按使用场景（徒步/露营/骑行）、核心材质与防护等级分层，区分轻量化便携款与重型耐用款。"],
            "step6_1": ["Amazon 建品核对 Sport Type、Material、Water Resistance Level 与承重/安全属性。"],
            "step7": ["主副图突出动态户外实拍与核心结构拆解，尺码/承重对比清晰可读。"],
            "step8": ["A+ 承接多地形/极端天气测试、折叠或安装步骤以及多版本结构对比。"],
        },
    },
)


def resolve_project_category_profile(proj: dict[str, Any]) -> dict[str, Any] | None:
    cat_txt = str(proj.get("category") or "").strip().lower()
    name_txt = str(proj.get("name") or "").strip().lower()
    for field_name, text in (("category", cat_txt), ("name", name_txt)):
        if not text:
            continue
        for prof in LAUNCH_CATEGORY_HINTS:
            if any(kw in text for kw in prof["keywords"]):
                return {
                    "id": prof["id"],
                    "name": prof["name"],
                    "matched_by": field_name,
                    "steps": prof["steps"],
                }
    return None


def _launch_root(root_override: Path | str | None = None) -> Path:
    if root_override is not None:
        return Path(root_override)
    env_val = os.environ.get("PORTAL_LAUNCH_PRODUCTS_ROOT", "").strip()
    return Path(env_val) if env_val else DEFAULT_LAUNCH_ROOT


_OTHER_SITE_WB_RE = re.compile(r"[-_\s](UK|DE|JP|CA|FR|IT|ES|AU|MX|EU)$", re.IGNORECASE)


def _pick_main_workbook(folder: Path, spec: LaunchProjectSpec) -> Path | None:
    if not folder.is_dir():
        return None
    if spec.workbook_hint:
        cand = folder / spec.workbook_hint
        if cand.is_file():
            return cand
    for name in (f"{spec.code}.xlsx", f"{spec.code}.xlsm"):
        cand = folder / name
        if cand.is_file():
            return cand
    xlsx_files = [
        p for p in folder.glob("*.xlsx")
        if not p.name.startswith("~$")
        and "搜索词" not in p.name
        and "图需" not in p.name
        and "UK" not in p.name
        and not _OTHER_SITE_WB_RE.search(p.stem)
    ]
    return sorted(xlsx_files, key=lambda p: (len(p.stem), p.name))[0] if xlsx_files else None


def _inspect_workbook(wb_path: Path | None) -> dict[str, Any]:
    if wb_path is None or not wb_path.is_file():
        return {"path": "", "name": "", "sheets": {}, "sku_cols": [], "competitor_cols": [], "copy_preview": {}}
    sheets: dict[str, int] = {}
    sku_cols: list[str] = []
    competitor_cols: list[str] = []
    copy_preview: dict[str, list[dict[str, str]]] = {}
    wb = None
    try:
        wb = openpyxl.load_workbook(wb_path, read_only=True, data_only=True)
        for name in wb.sheetnames:
            ws = wb[name]
            non_empty = 0
            header_vals: list[str] = []
            raw_headers: list[str] = []
            sample_rows: list[dict[str, str]] = []
            capture_preview = name in _PREVIEW_SHEETS or any(k in name for k in ("标题", "五点", "长描述"))
            for idx, row in enumerate(ws.iter_rows(values_only=True)):
                if idx == 0:
                    raw_headers = [str(v).strip() if v is not None else "" for v in row]
                    header_vals = [h for h in raw_headers if h != ""]
                    continue
                vals = [str(v).strip() for v in row if v is not None and str(v).strip() != ""]
                if vals:
                    non_empty += 1
                    if capture_preview and len(sample_rows) < 4 and raw_headers:
                        row_dict: dict[str, str] = {}
                        for col_i, cell_v in enumerate(row):
                            if col_i >= len(raw_headers) or not raw_headers[col_i]:
                                continue
                            if cell_v is None:
                                continue
                            s_val = str(cell_v).strip()
                            if s_val:
                                row_dict[raw_headers[col_i]] = s_val[:280]
                        if row_dict:
                            sample_rows.append(row_dict)
            sheets[name] = non_empty
            if sample_rows:
                copy_preview[name] = sample_rows
            if name == "SKU":
                sku_cols = header_vals
            elif name == "竞品":
                competitor_cols = header_vals
    except Exception:
        pass
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass
    return {
        "path": str(wb_path),
        "name": wb_path.name,
        "sheets": sheets,
        "sku_cols": sku_cols,
        "competitor_cols": competitor_cols,
        "copy_preview": copy_preview,
    }


def _count_files_recursive(path: Path, exts: set[str] | None = None) -> int:
    if not path.is_dir():
        return 0
    cnt = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.name.startswith("~$"):
            if exts is None or p.suffix.lower() in exts:
                cnt += 1
    return cnt


def _classify_media_group(rel_parts: tuple[str, ...], file_name: str) -> str:
    joined = "/".join(rel_parts[:-1]).lower()
    nm = file_name.lower()
    if "主图" in joined and "副图" not in joined:
        return "main"
    if "a+" in joined or "1464" in joined or "1200" in joined:
        return "aplus"
    if "副图" in joined or "主副图" in joined or "2000x2000" in joined:
        return "sub"
    if nm.startswith("详情_") or "副图" in nm:
        return "sub"
    return "other"


def _inspect_media(folder: Path) -> dict[str, Any]:
    pic_dir = folder / "图片"
    if not pic_dir.is_dir():
        return {
            "total_images": 0,
            "original_images": 0,
            "main_images": 0,
            "sub_images": 0,
            "aplus_images": 0,
            "subfolders": [],
            "previews": [],
        }
    subfolders = [p.name for p in sorted(pic_dir.iterdir()) if p.is_dir()]
    total_imgs = _count_files_recursive(pic_dir, _IMAGE_EXTS)
    original_imgs = 0
    main_imgs = 0
    sub_imgs = 0
    aplus_imgs = 0
    for p in pic_dir.iterdir():
        if p.is_dir():
            nm = p.name.lower()
            c = _count_files_recursive(p, _IMAGE_EXTS)
            if "原图" in nm:
                original_imgs += c
            elif "主图" in nm and "副图" not in nm:
                main_imgs += c
            elif "a+" in nm or "1464" in nm or "1200" in nm:
                aplus_imgs += c
            elif "副图" in nm or "主副图" in nm or "2000x2000" in nm:
                sub_imgs += c
        elif p.is_file() and p.suffix.lower() in _IMAGE_EXTS:
            nm = p.name.lower()
            if nm.startswith("详情_") or "副图" in nm:
                sub_imgs += 1

    group_order = {"main": 0, "sub": 1, "aplus": 2, "other": 3}
    previews: list[dict[str, str]] = []
    for p in sorted(pic_dir.rglob("*")):
        if not p.is_file() or p.name.startswith("~$") or p.suffix.lower() not in _IMAGE_EXTS:
            continue
        rel = p.relative_to(pic_dir)
        grp = _classify_media_group(rel.parts, p.name)
        previews.append({
            "rel_path": rel.as_posix(),
            "name": p.name,
            "group": grp,
            "subfolder": rel.parts[0] if len(rel.parts) > 1 else "",
        })
    previews.sort(key=lambda item: (group_order.get(item["group"], 9), item["rel_path"]))
    return {
        "total_images": total_imgs,
        "original_images": original_imgs,
        "main_images": main_imgs,
        "sub_images": sub_imgs,
        "aplus_images": aplus_imgs,
        "subfolders": subfolders,
        "previews": previews[:36],
    }


def _validate_single_folder_name(folder_name: str) -> str:
    cleaned = (folder_name or "").strip()
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError("目录名称不能为空或为 . / ..")
    if "/" in cleaned or "\\" in cleaned or ":" in cleaned or ".." in cleaned:
        raise ValueError("目录名称不能包含路径分隔符或 ..")
    if Path(cleaned).name != cleaned:
        raise ValueError("目录名称不合法")
    return cleaned


def resolve_project_media_file(root: Path, folder_name: str, rel_path: str) -> Path:
    folder_clean = _validate_single_folder_name(folder_name)
    rel_clean = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not rel_clean or ".." in Path(rel_clean).parts:
        raise ValueError("非法的图片路径")
    pic_root = (root / folder_clean / "图片").resolve()
    target = (pic_root / rel_clean).resolve()
    if not target.is_relative_to(pic_root):
        raise ValueError("图片路径超出项目图片目录范围")
    if target.suffix.lower() not in _IMAGE_EXTS:
        raise ValueError("仅支持 jpg / jpeg / png / webp 图片格式")
    if not target.is_file():
        raise FileNotFoundError("未找到指定图片文件")
    return target


def _find_sheet(sheets: dict[str, int], *candidates: str) -> tuple[str, int]:
    for cand in candidates:
        if cand in sheets:
            return cand, sheets[cand]
    for name, cnt in sheets.items():
        for cand in candidates:
            if cand in name:
                return name, cnt
    return "", 0


def _evaluate_project(
    spec: LaunchProjectSpec,
    root: Path,
    live_by_line: dict[str, dict[str, int]],
    lingxing_docs: list[str],
) -> dict[str, Any]:
    folder = root / spec.folder
    wb_path = _pick_main_workbook(folder, spec)
    wb_info = _inspect_workbook(wb_path)
    sheets = wb_info["sheets"]
    sku_cols = wb_info["sku_cols"]
    comp_cols = wb_info.get("competitor_cols") or []
    media = _inspect_media(folder)

    upload_dir = folder / "批量上传"
    upload_files = [
        p.name for p in sorted(upload_dir.iterdir())
        if p.is_file() and not p.name.startswith("~$") and p.suffix.lower() in {".xlsm", ".xlsx", ".csv", ".json"}
    ] if upload_dir.is_dir() else []

    code_lower = spec.code.lower()
    matching_lx_docs = [
        name for name in lingxing_docs
        if name.lower().startswith(code_lower)
        and (len(name) == len(code_lower) or not name[len(code_lower)].isdigit())
    ]

    live = live_by_line.get(spec.code.upper()) or {"total": 0, "active": 0, "paired": 0}

    # Step 1: 基础信息和产品图片
    _, sku_rows = _find_sheet(sheets, "SKU")
    has_main_or_imgs = media["main_images"] > 0 or media["total_images"] > 0
    if sku_rows > 0 and has_main_or_imgs:
        s1_status = "done"
    elif sku_rows > 0 or has_main_or_imgs:
        s1_status = "in_progress"
    else:
        s1_status = "pending"
    s1_gaps = []
    if sku_rows == 0:
        s1_gaps.append("缺 SKU 表数据")
    if not has_main_or_imgs:
        s1_gaps.append("缺产品主图/实拍素材")

    # Step 2: 竞品 ASIN 与相似度
    comp_name, comp_rows = _find_sheet(sheets, "竞品")
    has_pat = any("pat" in c.lower() for c in comp_cols)
    if comp_rows > 0:
        s2_status = "done"
    elif comp_name:
        s2_status = "in_progress"
    else:
        s2_status = "pending"
    s2_gaps = [] if comp_rows > 0 else ["待建「竞品」表并抓取前台信息"]

    # Step 3: 投放词、否定词与补查竞品
    kw_name, kw_rows = _find_sheet(sheets, "关键词", "关键词精准", "关键词扩展")
    neg_name, neg_rows = _find_sheet(sheets, "否词", "否定词组")
    if kw_rows > 0 and neg_rows > 0:
        s3_status = "done"
    elif kw_rows > 0 or neg_rows > 0 or has_pat:
        s3_status = "in_progress"
    else:
        s3_status = "pending"
    s3_gaps = []
    if kw_rows == 0:
        s3_gaps.append("缺关键词库")
    if neg_rows == 0:
        s3_gaps.append("缺否词表")

    # Step 4: 产品优化建议和定价方案
    has_price_col = any(any(w in c for w in ("售价", "价格", "Price")) for c in sku_cols)
    has_cost_col = any(any(w in c for w in ("采购", "成本", "头程")) for c in sku_cols)
    if sku_rows > 0 and has_price_col and has_cost_col:
        s4_status = "done"
    elif sku_rows > 0 and (has_price_col or has_cost_col):
        s4_status = "in_progress"
    else:
        s4_status = "pending"
    s4_gaps = []
    if not has_price_col:
        s4_gaps.append("SKU 表缺售价列")
    if not has_cost_col:
        s4_gaps.append("SKU 表缺成本/头程列")

    # Step 5: Listing 文案
    _, title_rows = _find_sheet(sheets, "标题和亮点", "标题亮点", "标题")
    _, bp_rows = _find_sheet(sheets, "五点")
    _, desc_rows = _find_sheet(sheets, "长描述")
    _, st_rows = _find_sheet(sheets, "ST")
    copy_hits = sum(1 for n in (title_rows, bp_rows, desc_rows, st_rows) if n > 0)
    if copy_hits == 4:
        s5_status = "done"
    elif copy_hits > 0:
        s5_status = "in_progress"
    else:
        s5_status = "pending"
    s5_gaps = [lbl for lbl, n in (("标题和亮点", title_rows), ("五点", bp_rows), ("长描述", desc_rows), ("ST", st_rows)) if n == 0]

    # Step 6.1: Amazon 建品
    if live["total"] > 0:
        s61_status = "done"
    elif upload_files:
        s61_status = "in_progress"
    else:
        s61_status = "pending"
    s61_gaps = []
    if live["total"] == 0:
        s61_gaps.append("SP-API 尚未回读到已建品 ASIN" if upload_files else "待生成批量上传表并提交 Amazon")

    # Step 6.2: 领星建品与 Listing 配对
    if live["paired"] > 0:
        s62_status = "done"
    elif matching_lx_docs:
        s62_status = "in_progress"
    else:
        s62_status = "pending"
    s62_gaps = []
    if live["paired"] == 0:
        s62_gaps.append("领星尚未完成 Listing 配对" if matching_lx_docs else "待生成领星导入表并配对")

    # Step 7: Listing 副图制作与同步
    if media["sub_images"] > 0:
        s7_status = "done"
    elif media["total_images"] > 0:
        s7_status = "in_progress"
    else:
        s7_status = "pending"
    s7_gaps = [] if media["sub_images"] > 0 else ["待输出定稿副图（2000×2000）"]

    # Step 8: 高级 A+ 制作与同步
    if media["aplus_images"] > 0:
        s8_status = "done"
    else:
        s8_status = "pending"
    s8_gaps = [] if media["aplus_images"] > 0 else ["待输出高级 A+（1464×600 / 1200×900）"]

    steps = [
        {
            "id": "step1",
            "code": "Step 1",
            "title": "基础信息与产品图片",
            "status": s1_status,
            "evidence": f"SKU {sku_rows} 行 · 图片 {media['total_images']} 张（主图 {media['main_images']}）",
            "gaps": s1_gaps,
        },
        {
            "id": "step2",
            "code": "Step 2",
            "title": "竞品 ASIN 与相似度",
            "status": s2_status,
            "evidence": f"竞品 {comp_rows} 行" + (" · 已含 PAT 策略列" if has_pat else ""),
            "gaps": s2_gaps,
        },
        {
            "id": "step3",
            "code": "Step 3",
            "title": "投放词、否词与补查",
            "status": s3_status,
            "evidence": f"关键词 {kw_rows} 行 · 否词 {neg_rows} 行",
            "gaps": s3_gaps,
        },
        {
            "id": "step4",
            "code": "Step 4",
            "title": "产品优化与定价方案",
            "status": s4_status,
            "evidence": ("已含定价与成本字段" if s4_status == "done" else "待核对售价与成本字段"),
            "gaps": s4_gaps,
        },
        {
            "id": "step5",
            "code": "Step 5",
            "title": "Listing 文案",
            "status": s5_status,
            "evidence": f"标题 {title_rows} · 五点 {bp_rows} · 长描述 {desc_rows} · ST {st_rows}",
            "gaps": [f"缺「{g}」" for g in s5_gaps],
        },
        {
            "id": "step6_1",
            "code": "Step 6.1",
            "title": "Amazon 建品",
            "status": s61_status,
            "evidence": f"上传模板 {len(upload_files)} 个 · 已入库 SKU {live['total']}（Active {live['active']}）",
            "gaps": s61_gaps,
        },
        {
            "id": "step6_2",
            "code": "Step 6.2",
            "title": "领星建品与配对",
            "status": s62_status,
            "evidence": f"领星导入表 {len(matching_lx_docs)} 个 · 已配对 {live['paired']} 个",
            "gaps": s62_gaps,
        },
        {
            "id": "step7",
            "code": "Step 7",
            "title": "Listing 副图制作与同步",
            "status": s7_status,
            "evidence": f"副图 {media['sub_images']} 张",
            "gaps": s7_gaps,
        },
        {
            "id": "step8",
            "code": "Step 8",
            "title": "高级 A+ 制作与同步",
            "status": s8_status,
            "evidence": f"高级 A+ {media['aplus_images']} 张",
            "gaps": s8_gaps,
        },
    ]

    done_count = sum(1 for st in steps if st["status"] == "done")
    next_step = next((st for st in steps if st["status"] != "done"), None)
    return {
        "code": spec.code,
        "name": spec.name,
        "folder": spec.folder,
        "folder_exists": folder.is_dir(),
        "stage_group": spec.stage_group,
        "workbook": wb_info["name"],
        "sheets": [{"name": k, "rows": v} for k, v in sheets.items()],
        "copy_preview": wb_info.get("copy_preview") or {},
        "media": media,
        "upload_files": upload_files,
        "lingxing_docs": matching_lx_docs,
        "live": live,
        "steps": steps,
        "done_steps": done_count,
        "total_steps": len(steps),
        "current_step": next_step["code"] if next_step else "全部完成",
        "current_step_title": next_step["title"] if next_step else "已完成全部 Step 1–8",
        "gap_count": sum(len(st["gaps"]) for st in steps),
    }


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _compute_live_by_line(
    store: CatalogStore,
    specs: list[tuple[str, str]],
) -> dict[str, dict[str, int]]:
    """Aggregate CatalogStore SKUs by project code. specs is [(project_code, linked_line)]."""
    live_rows = store.query_skus(limit=5000)["items"]
    live_by_code: dict[str, dict[str, int]] = {}
    normalized = [(code.upper(), (line or code).strip().upper()) for code, line in specs]
    for r in live_rows:
        row_line = str(r.get("product_line") or "").strip().upper()
        msku = str(r.get("msku") or "").strip().upper()
        matched_codes: list[str] = []
        for code_u, target_u in normalized:
            if not target_u:
                continue
            if (
                row_line == target_u
                or msku == target_u
                or msku.startswith(target_u + "-")
                or msku.startswith("HG-" + target_u)
            ):
                matched_codes.append(code_u)
        for mc in matched_codes:
            bucket = live_by_code.setdefault(mc, {"total": 0, "active": 0, "paired": 0})
            bucket["total"] += 1
            if str(r.get("listing_status") or "").lower() == "active":
                bucket["active"] += 1
            if str(r.get("local_sku") or "").strip():
                bucket["paired"] += 1
    return live_by_code


def _read_lingxing_docs(root: Path) -> list[str]:
    lx_doc_dir = root / "领星文档"
    if not lx_doc_dir.is_dir():
        return []
    return [
        p.name for p in sorted(lx_doc_dir.iterdir())
        if p.is_file() and not p.name.startswith("~$")
    ]


def scan_launch_projects(
    store: CatalogStore,
    *,
    root_dir: Path | str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Scan Howgo Step 1-8 new-product launch folders and cross-check live CatalogStore SKUs."""
    root = _launch_root(root_dir)
    cache_key = str(root)
    now = time.monotonic()
    if not force_refresh:
        with _CACHE_LOCK:
            cached = _CACHE_DATA.get(cache_key)
            if cached and (now - cached[0]) < _CACHE_TTL_SEC:
                return cached[1]

    live_by_line = _compute_live_by_line(store, [(s.code, s.code) for s in DEFAULT_LAUNCH_PROJECTS])
    lingxing_docs = _read_lingxing_docs(root)

    projects = [_evaluate_project(spec, root, live_by_line, lingxing_docs) for spec in DEFAULT_LAUNCH_PROJECTS]
    payload = {
        "root": str(root),
        "root_exists": root.is_dir(),
        "projects": projects,
        "summary": {
            "total": len(projects),
            "pending_launch": sum(1 for p in projects if p["stage_group"] == "pending"),
            "completed": sum(1 for p in projects if p["done_steps"] == p["total_steps"]),
            "live_linked": sum(1 for p in projects if p["live"]["total"] > 0),
        },
    }
    with _CACHE_LOCK:
        _CACHE_DATA[cache_key] = (now, payload)
    return payload


class LaunchWorkflowStore:
    """SQLite-backed store for guided Step 1-8 launch & existing-product optimization workflows."""

    _CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")

    def __init__(self, sqlite_path: Path | str | None = None) -> None:
        self._path = Path(sqlite_path or DEFAULT_LAUNCH_DB)
        self._lock = threading.Lock()
        self._initialized = False

    def _connect(self) -> AbstractContextManager[sqlite3.Connection]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite_session(self._path)

    def _init_locked(self) -> None:
        if self._initialized:
            return
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS launch_projects (
                    code TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'new_launch',
                    brand TEXT NOT NULL DEFAULT 'HowGo',
                    store_name TEXT NOT NULL DEFAULT 'HowGo US',
                    marketplace TEXT NOT NULL DEFAULT 'US',
                    language TEXT NOT NULL DEFAULT 'en-US',
                    category TEXT NOT NULL DEFAULT '',
                    fulfillment TEXT NOT NULL DEFAULT 'FBA',
                    variation_theme TEXT NOT NULL DEFAULT '',
                    owner TEXT NOT NULL DEFAULT '',
                    folder TEXT NOT NULL DEFAULT '',
                    workbook_hint TEXT NOT NULL DEFAULT '',
                    linked_line TEXT NOT NULL DEFAULT '',
                    current_step_id TEXT NOT NULL DEFAULT 'step1',
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_by TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS launch_step_records (
                    project_code TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    checked_items TEXT NOT NULL DEFAULT '[]',
                    input_version TEXT NOT NULL DEFAULT '',
                    output_summary TEXT NOT NULL DEFAULT '',
                    decision_note TEXT NOT NULL DEFAULT '',
                    pending_items TEXT NOT NULL DEFAULT '',
                    final_message_id INTEGER,
                    updated_by TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (project_code, step_id)
                );
                CREATE TABLE IF NOT EXISTS launch_step_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_code TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    version_label TEXT NOT NULL DEFAULT '',
                    is_final INTEGER NOT NULL DEFAULT 0,
                    created_by TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_launch_msg_proj_step
                    ON launch_step_messages(project_code, step_id, id);
                CREATE TABLE IF NOT EXISTS launch_intake_values (
                    project_code TEXT NOT NULL,
                    field_id TEXT NOT NULL,
                    value TEXT NOT NULL DEFAULT '',
                    updated_by TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (project_code, field_id),
                    FOREIGN KEY (project_code) REFERENCES launch_projects(code) ON DELETE CASCADE
                );
                """
            )
            conn.commit()
        self._initialized = True

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["archived"] = bool(d.get("archived"))
        return d

    @staticmethod
    def _row_to_step_record(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            parsed = json.loads(d.get("checked_items") or "[]")
            d["checked_items"] = [str(x) for x in parsed] if isinstance(parsed, list) else []
        except (TypeError, ValueError):
            d["checked_items"] = []
        return d

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_final"] = bool(d.get("is_final"))
        return d

    def list_projects(self, include_archived: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                if include_archived:
                    rows = conn.execute("SELECT * FROM launch_projects ORDER BY updated_at DESC, code ASC").fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM launch_projects WHERE archived = 0 ORDER BY updated_at DESC, code ASC"
                    ).fetchall()
        return [self._row_to_project(r) for r in rows]

    def get_project(self, code: str) -> dict[str, Any] | None:
        cu = (code or "").strip().upper()
        if not cu:
            return None
        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM launch_projects WHERE code = ?", (cu,)).fetchone()
        return self._row_to_project(row) if row else None

    def create_project(self, data: dict[str, Any], username: str) -> dict[str, Any]:
        raw_code = str(data.get("code") or "").strip().upper()
        if not self._CODE_RE.fullmatch(raw_code):
            raise ValueError("产品代号仅支持 1-32 位字母、数字、下划线或连字符")
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("请填写产品名称")
        mode = str(data.get("mode") or "new_launch").strip()
        if mode not in ALLOWED_MODES:
            raise ValueError("工作流类型仅支持 new_launch 或 optimize_existing")
        current_step_id = str(data.get("current_step_id") or "step1").strip()
        if current_step_id not in STEP_IDS:
            raise ValueError("无效的起始步骤")
        folder = str(data.get("folder") or "").strip()
        if folder:
            folder = _validate_single_folder_name(folder)
        else:
            folder = f"{raw_code} {name}".strip()
            folder = re.sub(r'[\\/:*?"<>|]', "_", folder)

        now = _now_iso()
        record = {
            "code": raw_code,
            "name": name,
            "mode": mode,
            "brand": str(data.get("brand") or "HowGo").strip() or "HowGo",
            "store_name": str(data.get("store_name") or "HowGo US").strip(),
            "marketplace": str(data.get("marketplace") or "US").strip().upper() or "US",
            "language": str(data.get("language") or "en-US").strip() or "en-US",
            "category": str(data.get("category") or "").strip(),
            "fulfillment": str(data.get("fulfillment") or "FBA").strip().upper() or "FBA",
            "variation_theme": str(data.get("variation_theme") or "").strip(),
            "owner": str(data.get("owner") or username).strip(),
            "folder": folder,
            "workbook_hint": str(data.get("workbook_hint") or f"{raw_code}.xlsx").strip(),
            "linked_line": str(data.get("linked_line") or raw_code).strip().upper(),
            "current_step_id": current_step_id,
            "archived": 0,
            "created_by": username,
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                existing = conn.execute("SELECT 1 FROM launch_projects WHERE code = ?", (raw_code,)).fetchone()
                if existing:
                    raise FileExistsError(f"项目代号 {raw_code} 已存在")
                conn.execute(
                    """
                    INSERT INTO launch_projects (
                        code, name, mode, brand, store_name, marketplace, language,
                        category, fulfillment, variation_theme, owner, folder, workbook_hint,
                        linked_line, current_step_id, archived, created_by, created_at, updated_at
                    ) VALUES (
                        :code, :name, :mode, :brand, :store_name, :marketplace, :language,
                        :category, :fulfillment, :variation_theme, :owner, :folder, :workbook_hint,
                        :linked_line, :current_step_id, :archived, :created_by, :created_at, :updated_at
                    )
                    """,
                    record,
                )
                conn.commit()
        return self.get_project(raw_code) or {**record, "archived": False}

    def update_project(self, code: str, patch: dict[str, Any], username: str) -> dict[str, Any]:
        cu = (code or "").strip().upper()
        allowed = (
            "name", "mode", "brand", "store_name", "marketplace", "language",
            "category", "fulfillment", "variation_theme", "owner", "folder",
            "workbook_hint", "linked_line", "current_step_id", "archived",
        )
        updates: dict[str, Any] = {}
        for k in allowed:
            if k not in patch or patch[k] is None:
                continue
            val = patch[k]
            if k == "mode":
                if val not in ALLOWED_MODES:
                    raise ValueError("工作流类型无效")
            elif k == "current_step_id":
                if val not in STEP_IDS:
                    raise ValueError("无效的步骤 ID")
            elif k == "folder":
                val = _validate_single_folder_name(str(val))
            elif k == "archived":
                val = 1 if val else 0
            elif k in {"marketplace", "fulfillment", "linked_line"}:
                val = str(val).strip().upper()
            else:
                val = str(val).strip()
            updates[k] = val

        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                existing = conn.execute("SELECT * FROM launch_projects WHERE code = ?", (cu,)).fetchone()
                if not existing:
                    raise KeyError(cu)
                if updates:
                    updates["updated_at"] = _now_iso()
                    assigns = ", ".join(f"{k} = :{k}" for k in updates)
                    updates["code"] = cu
                    conn.execute(f"UPDATE launch_projects SET {assigns} WHERE code = :code", updates)
                    conn.commit()
                row = conn.execute("SELECT * FROM launch_projects WHERE code = ?", (cu,)).fetchone()
        return self._row_to_project(row)

    def get_step_records(self, project_code: str) -> dict[str, dict[str, Any]]:
        cu = (project_code or "").strip().upper()
        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM launch_step_records WHERE project_code = ?",
                    (cu,),
                ).fetchall()
        return {r["step_id"]: self._row_to_step_record(r) for r in rows}

    def upsert_step_record(
        self,
        project_code: str,
        step_id: str,
        payload: dict[str, Any],
        username: str,
        *,
        advance: bool = False,
    ) -> tuple[dict[str, Any], str]:
        cu = (project_code or "").strip().upper()
        if step_id not in STEP_IDS:
            raise ValueError(f"无效的步骤 ID: {step_id}")
        status = str(payload.get("status") or ("approved" if advance else "in_progress")).strip()
        if advance:
            status = "approved"
        if status not in ALLOWED_STEP_STATUSES:
            raise ValueError(f"无效的步骤状态: {status}")
        raw_checked = payload.get("checked_items") or []
        checked_items = [str(x) for x in raw_checked if str(x).strip()]
        now = _now_iso()

        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                proj = conn.execute("SELECT * FROM launch_projects WHERE code = ?", (cu,)).fetchone()
                if not proj:
                    raise KeyError(cu)
                prev_rec = conn.execute(
                    "SELECT * FROM launch_step_records WHERE project_code = ? AND step_id = ?",
                    (cu, step_id),
                ).fetchone()
                final_msg_id = prev_rec["final_message_id"] if prev_rec else None
                conn.execute(
                    """
                    INSERT INTO launch_step_records (
                        project_code, step_id, status, checked_items, input_version,
                        output_summary, decision_note, pending_items, final_message_id,
                        updated_by, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_code, step_id) DO UPDATE SET
                        status = excluded.status,
                        checked_items = excluded.checked_items,
                        input_version = excluded.input_version,
                        output_summary = excluded.output_summary,
                        decision_note = excluded.decision_note,
                        pending_items = excluded.pending_items,
                        updated_by = excluded.updated_by,
                        updated_at = excluded.updated_at
                    """,
                    (
                        cu,
                        step_id,
                        status,
                        json.dumps(checked_items, ensure_ascii=False),
                        str(payload.get("input_version") or "").strip(),
                        str(payload.get("output_summary") or "").strip(),
                        str(payload.get("decision_note") or "").strip(),
                        str(payload.get("pending_items") or "").strip(),
                        final_msg_id,
                        username,
                        now,
                    ),
                )

                next_step_id = proj["current_step_id"]
                if advance:
                    all_recs = {
                        r["step_id"]: r["status"]
                        for r in conn.execute(
                            "SELECT step_id, status FROM launch_step_records WHERE project_code = ?",
                            (cu,),
                        ).fetchall()
                    }
                    idx = STEP_IDS.index(step_id)
                    chosen = None
                    for cand in STEP_IDS[idx + 1:]:
                        if all_recs.get(cand) != "approved":
                            chosen = cand
                            break
                    if chosen is None:
                        for cand in STEP_IDS:
                            if all_recs.get(cand) != "approved":
                                chosen = cand
                                break
                    next_step_id = chosen or STEP_IDS[-1]

                conn.execute(
                    "UPDATE launch_projects SET current_step_id = ?, updated_at = ? WHERE code = ?",
                    (next_step_id, now, cu),
                )
                conn.commit()
                saved = conn.execute(
                    "SELECT * FROM launch_step_records WHERE project_code = ? AND step_id = ?",
                    (cu, step_id),
                ).fetchone()
        return self._row_to_step_record(saved), next_step_id

    def list_step_messages(self, project_code: str, step_id: str | None = None) -> list[dict[str, Any]]:
        cu = (project_code or "").strip().upper()
        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                if step_id:
                    rows = conn.execute(
                        "SELECT * FROM launch_step_messages WHERE project_code = ? AND step_id = ? ORDER BY id ASC",
                        (cu, step_id),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM launch_step_messages WHERE project_code = ? ORDER BY id ASC",
                        (cu,),
                    ).fetchall()
        return [self._row_to_message(r) for r in rows]

    def add_step_message(
        self,
        project_code: str,
        step_id: str,
        role: str,
        content: str,
        username: str,
        *,
        version_label: str = "",
    ) -> dict[str, Any]:
        cu = (project_code or "").strip().upper()
        if step_id not in STEP_IDS:
            raise ValueError(f"无效的步骤 ID: {step_id}")
        if role not in {"user", "assistant", "note"}:
            raise ValueError("消息角色无效")
        text = (content or "").strip()
        if not text:
            raise ValueError("消息内容不能为空")
        now = _now_iso()
        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                proj = conn.execute("SELECT 1 FROM launch_projects WHERE code = ?", (cu,)).fetchone()
                if not proj:
                    raise KeyError(cu)
                v_label = (version_label or "").strip()
                if role == "assistant" and not v_label:
                    cnt_row = conn.execute(
                        "SELECT COUNT(*) AS cnt FROM launch_step_messages WHERE project_code = ? AND step_id = ? AND role = 'assistant'",
                        (cu, step_id),
                    ).fetchone()
                    v_label = f"v{int(cnt_row['cnt']) + 1}"
                cur = conn.execute(
                    """
                    INSERT INTO launch_step_messages (
                        project_code, step_id, role, content, version_label, is_final, created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (cu, step_id, role, text, v_label, username, now),
                )
                msg_id = cur.lastrowid
                conn.execute(
                    "UPDATE launch_projects SET updated_at = ? WHERE code = ?",
                    (now, cu),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM launch_step_messages WHERE id = ?", (msg_id,)).fetchone()
        return self._row_to_message(row)

    def finalize_step_message(
        self,
        project_code: str,
        step_id: str,
        message_id: int,
        username: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        cu = (project_code or "").strip().upper()
        if step_id not in STEP_IDS:
            raise ValueError(f"无效的步骤 ID: {step_id}")
        now = _now_iso()
        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                msg = conn.execute(
                    "SELECT * FROM launch_step_messages WHERE id = ? AND project_code = ? AND step_id = ?",
                    (int(message_id), cu, step_id),
                ).fetchone()
                if not msg:
                    raise KeyError(str(message_id))
                conn.execute(
                    "UPDATE launch_step_messages SET is_final = 0 WHERE project_code = ? AND step_id = ?",
                    (cu, step_id),
                )
                conn.execute(
                    "UPDATE launch_step_messages SET is_final = 1 WHERE id = ?",
                    (int(message_id),),
                )
                prev_rec = conn.execute(
                    "SELECT * FROM launch_step_records WHERE project_code = ? AND step_id = ?",
                    (cu, step_id),
                ).fetchone()
                next_status = "in_progress"
                if prev_rec and prev_rec["status"] in {"approved", "needs_revision"}:
                    next_status = prev_rec["status"]
                v_label = (msg["version_label"] or "").strip()
                snippet = str(msg["content"]).strip()
                if len(snippet) > 600:
                    snippet = snippet[:600] + "…"
                summary_text = f"[{v_label}] {snippet}" if v_label else snippet
                checked_json = prev_rec["checked_items"] if prev_rec else "[]"
                decision_note = prev_rec["decision_note"] if prev_rec else ""
                pending_items = prev_rec["pending_items"] if prev_rec else ""
                conn.execute(
                    """
                    INSERT INTO launch_step_records (
                        project_code, step_id, status, checked_items, input_version,
                        output_summary, decision_note, pending_items, final_message_id,
                        updated_by, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_code, step_id) DO UPDATE SET
                        status = excluded.status,
                        input_version = CASE WHEN excluded.input_version != '' THEN excluded.input_version ELSE launch_step_records.input_version END,
                        output_summary = excluded.output_summary,
                        final_message_id = excluded.final_message_id,
                        updated_by = excluded.updated_by,
                        updated_at = excluded.updated_at
                    """,
                    (
                        cu,
                        step_id,
                        next_status,
                        checked_json,
                        v_label,
                        summary_text,
                        decision_note,
                        pending_items,
                        int(message_id),
                        username,
                        now,
                    ),
                )
                conn.execute("UPDATE launch_projects SET updated_at = ? WHERE code = ?", (now, cu))
                conn.commit()
                updated_msg = conn.execute("SELECT * FROM launch_step_messages WHERE id = ?", (int(message_id),)).fetchone()
                updated_rec = conn.execute(
                    "SELECT * FROM launch_step_records WHERE project_code = ? AND step_id = ?",
                    (cu, step_id),
                ).fetchone()
        return self._row_to_message(updated_msg), self._row_to_step_record(updated_rec)

    def get_intake_values(self, project_code: str) -> dict[str, dict[str, str]]:
        cu = (project_code or "").strip().upper()
        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT field_id, value, updated_by, updated_at FROM launch_intake_values WHERE project_code = ?",
                    (cu,),
                ).fetchall()
        return {
            r["field_id"]: {
                "value": str(r["value"] or ""),
                "updated_by": str(r["updated_by"] or ""),
                "updated_at": str(r["updated_at"] or ""),
            }
            for r in rows
        }

    def upsert_intake_values(
        self,
        project_code: str,
        values: dict[str, str],
        username: str,
    ) -> dict[str, dict[str, str]]:
        cu = (project_code or "").strip().upper()
        now = _now_iso()
        cleaned: list[tuple[str, str]] = []
        for fid, val in (values or {}).items():
            f_str = str(fid or "").strip()
            if f_str not in LAUNCH_INTAKE_FIELD_IDS:
                raise ValueError(f"无效的资料表字段 ID: {f_str}")
            v_str = str(val or "").strip()
            if len(v_str) > 2000:
                v_str = v_str[:2000]
            cleaned.append((f_str, v_str))

        with self._lock:
            self._init_locked()
            with self._connect() as conn:
                proj = conn.execute("SELECT 1 FROM launch_projects WHERE code = ?", (cu,)).fetchone()
                if not proj:
                    raise KeyError(cu)
                for f_str, v_str in cleaned:
                    conn.execute(
                        """
                        INSERT INTO launch_intake_values (project_code, field_id, value, updated_by, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(project_code, field_id) DO UPDATE SET
                            value = excluded.value,
                            updated_by = excluded.updated_by,
                            updated_at = excluded.updated_at
                        """,
                        (cu, f_str, v_str, username, now),
                    )
                conn.execute("UPDATE launch_projects SET updated_at = ? WHERE code = ?", (now, cu))
                conn.commit()
        return self.get_intake_values(cu)


def default_launch_store() -> LaunchWorkflowStore:
    override = os.environ.get("PORTAL_LAUNCH_DB", "").strip()
    return LaunchWorkflowStore(sqlite_path=override or DEFAULT_LAUNCH_DB)


def get_launch_llm_config() -> dict[str, Any]:
    base = os.environ.get("PORTAL_LAUNCH_LLM_BASE_URL", "").strip()
    key = os.environ.get("PORTAL_LAUNCH_LLM_API_KEY", "").strip()
    model = os.environ.get("PORTAL_LAUNCH_LLM_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
    return {
        "configured": bool(base and key),
        "model": model,
    }


def generate_launch_step_reply(
    project: dict[str, Any],
    step_obj: dict[str, Any],
    history: list[dict[str, Any]],
    user_message: str,
) -> str:
    base = os.environ.get("PORTAL_LAUNCH_LLM_BASE_URL", "").strip().rstrip("/")
    key = os.environ.get("PORTAL_LAUNCH_LLM_API_KEY", "").strip()
    model = os.environ.get("PORTAL_LAUNCH_LLM_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
    if not base or not key:
        raise RuntimeError("未配置 PORTAL_LAUNCH_LLM_BASE_URL / PORTAL_LAUNCH_LLM_API_KEY")

    sys_parts = [
        f"你是 HowGo 亚马逊运营工作流助手，正在与用户多轮打磨 {project.get('code')}（{project.get('name')}）的 {step_obj.get('code')}「{step_obj.get('title')}」。",
        f"模式：{project.get('mode')} | 站点：{project.get('marketplace')} | 语言：{project.get('language')} | 品牌：{project.get('brand')} | 履约：{project.get('fulfillment')}",
        f"本步目标交付：{step_obj.get('handoff', '')}",
        f"自动核验现状：{step_obj.get('evidence', '')}",
    ]
    gaps = step_obj.get("gaps") or []
    if gaps:
        sys_parts.append("当前缺口：" + "；".join(str(g) for g in gaps))
    copy_prev = project.get("copy_preview") or {}
    if step_obj.get("id") == "step5" and copy_prev:
        sys_parts.append("当前运营表文案摘录：" + json.dumps(copy_prev, ensure_ascii=False)[:1500])
    sys_parts.append("请基于用户反馈直接给出可直接落地的优化版本或具体方案，保持结构清晰、便于多轮修订。")

    messages: list[dict[str, str]] = [{"role": "system", "content": "\n".join(sys_parts)}]
    for m in history[-12:]:
        role = "assistant" if m.get("role") == "assistant" else "user"
        messages.append({"role": role, "content": str(m.get("content") or "")})
    messages.append({"role": "user", "content": user_message})

    endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    body = json.dumps({"model": model, "messages": messages, "temperature": 0.4}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60.0) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    choices = raw.get("choices") or []
    if not choices:
        raise RuntimeError("LLM 未返回有效候选内容")
    content = str(choices[0].get("message", {}).get("content") or "").strip()
    if not content:
        raise RuntimeError("LLM 返回内容为空")
    return content


DEFAULT_SKU_HEADERS: tuple[str, ...] = (
    "ASIN", "MSKU", "FNSKU", "父ASIN", "状态", "销量级别", "备注",
    "品名", "颜色", "尺寸", "重量lb", "包装尺寸in",
    "成本RMB", "头程RMB", "成本", "头程", "申报价", "原价", "折扣",
    "售价", "佣金", "FBA尾程", "入仓费W", "余额", "毛利", "毛利率",
)
_SKU_COL_WIDTHS: tuple[float, ...] = (
    12, 16, 13, 12, 8, 10, 14,
    18, 12, 10, 9, 15,
    10, 10, 9, 9, 9, 9, 9,
    9, 9, 10, 10, 9, 11, 10,
)


def _populate_intake_worksheet(
    ws: Any,
    items: list[dict[str, Any]],
    code: str,
    name: str,
) -> None:
    from openpyxl.styles import Font

    ws.append([f"上新资料表（第 1 步，一次收齐） - {code} {name}".strip()])
    ws.append(["先填“必填”，再看“条件必填”的条件是否适用；不知道就写“不知道”，没有就写“无”，不要留空。"])
    ws.append(["序号", "类别", "项", "级别", "说明 / 条件", "用在第几步", "填写", "核对提示"])
    for item in items:
        ws.append([
            item.get("seq"),
            item.get("group"),
            item.get("label"),
            item.get("level"),
            item.get("hint", ""),
            item.get("used_in", ""),
            item.get("value", ""),
            item.get("note", ""),
        ])
    bold = Font(bold=True)
    ws.cell(1, 1).font = bold
    for ci in range(1, 9):
        ws.cell(3, ci).font = bold
    for col_letter, width in (
        ("A", 6), ("B", 10), ("C", 38), ("D", 10),
        ("E", 34), ("F", 11), ("G", 40), ("H", 34),
    ):
        ws.column_dimensions[col_letter].width = width


def _populate_sku_worksheet(ws: Any) -> None:
    from openpyxl.styles import Font, PatternFill

    ws.append(list(DEFAULT_SKU_HEADERS))
    bold = Font(bold=True)
    yellow_fill = PatternFill(fill_type="solid", fgColor="FFFFFF00")
    for idx, h in enumerate(DEFAULT_SKU_HEADERS, start=1):
        cell = ws.cell(1, idx)
        cell.font = bold
        if h in {"毛利", "毛利率"}:
            cell.fill = yellow_fill
        col_letter = openpyxl.utils.get_column_letter(idx)
        ws.column_dimensions[col_letter].width = _SKU_COL_WIDTHS[idx - 1]


def scaffold_launch_workspace(
    root: Path | str,
    folder_name: str,
    code: str,
    *,
    name: str = "",
    brand: str = "HowGo",
    marketplace: str = "US",
    fulfillment: str = "FBA",
    mode: str = "new_launch",
) -> dict[str, Any]:
    root_path = Path(root).resolve()
    folder_clean = _validate_single_folder_name(folder_name)
    target_dir = (root_path / folder_clean).resolve()
    if not target_dir.is_relative_to(root_path):
        raise ValueError("目标目录超出产品根目录")

    created_dirs: list[str] = []
    for sub in ("", "图片/原图", "图片/主图", "图片/副图", "图片/A+", "图片/A+/高清图片", "批量上传"):
        d = target_dir / sub if sub else target_dir
        if not d.exists():
            created_dirs.append(sub or folder_clean)
        d.mkdir(parents=True, exist_ok=True)

    code_u = code.strip().upper()
    wb_path = target_dir / f"{code_u}.xlsx"
    created_wb = False
    if not wb_path.exists():
        prefill_by_seq = {
            1: (name or "").strip(),
            2: code_u,
            3: f"{(brand or 'HowGo').strip()} / {(marketplace or 'US').strip()}",
            4: "全新" if mode == "new_launch" else "现有商品优化",
            5: f"{code_u}.xlsx",
        }
        template_wb = root_path / "运营规范" / "02_新品开发" / "运营表_空白模板.xlsx"
        wb = None
        if template_wb.is_file():
            try:
                wb = openpyxl.load_workbook(template_wb)
                sname = "上新资料表" if "上新资料表" in wb.sheetnames else ("资料表" if "资料表" in wb.sheetnames else "")
                if sname:
                    ws_in = wb[sname]
                    ws_in.cell(1, 1).value = f"上新资料表（第 1 步，一次收齐） - {code_u} {name}".strip()
                    for r_idx in range(4, ws_in.max_row + 1):
                        raw_seq = ws_in.cell(r_idx, 1).value
                        try:
                            seq_num = int(str(raw_seq).strip()) if raw_seq is not None else 0
                        except ValueError:
                            seq_num = 0
                        if seq_num in prefill_by_seq:
                            ws_in.cell(r_idx, 7).value = prefill_by_seq[seq_num]
            except Exception:
                if wb is not None:
                    try:
                        wb.close()
                    except Exception:
                        pass
                wb = None
        if wb is None:
            wb = openpyxl.Workbook()
            ws_intake = wb.active
            ws_intake.title = "上新资料表"
            init_items = [
                {
                    "seq": f["seq"],
                    "group": f["group"],
                    "label": f["label"],
                    "level": f["level"],
                    "hint": f["hint"],
                    "used_in": f["used_in"],
                    "value": prefill_by_seq.get(int(f["seq"]), ""),
                    "note": "",
                }
                for f in LAUNCH_INTAKE_FIELDS
            ]
            _populate_intake_worksheet(ws_intake, init_items, code_u, name)
            ws_sku = wb.create_sheet("SKU")
            _populate_sku_worksheet(ws_sku)

        wb.save(wb_path)
        wb.close()
        created_wb = True

    with _CACHE_LOCK:
        _CACHE_DATA.pop(str(Path(root)), None)
        _CACHE_DATA.pop(str(root_path), None)

    return {
        "folder": str(target_dir),
        "created_dirs": created_dirs,
        "workbook": wb_path.name,
        "created_workbook": created_wb,
    }


def _folder_mtime(path: Path) -> float:
    try:
        latest = path.stat().st_mtime
    except OSError:
        return 0.0
    try:
        for child in path.iterdir():
            if child.name.startswith("~$"):
                continue
            try:
                mt = child.stat().st_mtime
                if mt > latest:
                    latest = mt
            except OSError:
                continue
    except OSError:
        pass
    return latest


def list_import_candidates(
    launch_store: LaunchWorkflowStore,
    catalog_store: CatalogStore,
    *,
    root_dir: Path | str | None = None,
) -> dict[str, Any]:
    root = _launch_root(root_dir)
    registered = launch_store.list_projects(include_archived=True)
    reg_codes = {p["code"].upper() for p in registered}
    reg_folders = {p["folder"] for p in registered if p.get("folder")}
    reg_lines = {(p.get("linked_line") or p["code"]).upper() for p in registered}

    folders: list[dict[str, Any]] = []
    seen_folders: set[str] = set()
    for spec in DEFAULT_LAUNCH_PROJECTS:
        f_path = root / spec.folder
        if not f_path.is_dir():
            continue
        seen_folders.add(spec.folder)
        if spec.code.upper() in reg_codes or spec.folder in reg_folders:
            continue
        m_num = re.match(r"^(\d+)", spec.folder)
        ts = _folder_mtime(f_path)
        folders.append({
            "code": spec.code,
            "name": spec.name,
            "folder": spec.folder,
            "num": int(m_num.group(1)) if m_num else 10**9,
            "mtime_ts": round(ts, 2),
            "updated_at": datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds") if ts > 0 else "",
            "workbook_hint": spec.workbook_hint,
            "suggested_mode": "optimize_existing" if spec.stage_group == "active" else "new_launch",
            "stage_group": spec.stage_group,
        })

    if root.is_dir():
        numbered_entries: list[tuple[int, str, Path]] = []
        for entry in root.iterdir():
            if not entry.is_dir():
                continue
            fname = entry.name
            if fname in seen_folders or fname in reg_folders:
                continue
            m = re.match(r"^(\d+)", fname)
            if not m:
                continue
            numbered_entries.append((int(m.group(1)), fname, entry))

        for num_prefix, fname, entry in sorted(numbered_entries, key=lambda x: (x[0], x[1])):
            wb_found = _pick_main_workbook(entry, LaunchProjectSpec("TMP", fname, fname, "pending"))
            clean_code = ""
            if wb_found and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", wb_found.stem):
                clean_code = wb_found.stem.upper()
            if not clean_code:
                clean_code = f"P{num_prefix}"
            if clean_code in reg_codes:
                continue
            display_name = re.sub(r"^\d+[.\s、_-]*", "", fname).strip() or fname
            ts = _folder_mtime(entry)
            folders.append({
                "code": clean_code,
                "name": display_name,
                "folder": fname,
                "num": num_prefix,
                "mtime_ts": round(ts, 2),
                "updated_at": datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds") if ts > 0 else "",
                "workbook_hint": wb_found.name if wb_found else "",
                "suggested_mode": "new_launch",
                "stage_group": "custom",
            })

    folders.sort(key=lambda f: (f["num"], str(f.get("folder") or "")))

    line_buckets: dict[str, dict[str, Any]] = {}
    for row in catalog_store.query_skus(limit=5000)["items"]:
        line = str(row.get("product_line") or "").strip()
        if not line:
            continue
        lu = line.upper()
        b = line_buckets.setdefault(lu, {
            "code": line,
            "total_skus": 0,
            "active_skus": 0,
            "marketplaces": set(),
            "lifecycle": "",
            "sample_title": "",
            "already_registered": lu in reg_codes or lu in reg_lines,
        })
        b["total_skus"] += 1
        if str(row.get("listing_status") or "").lower() == "active":
            b["active_skus"] += 1
        if row.get("marketplace"):
            b["marketplaces"].add(str(row["marketplace"]).upper())
        if not b["lifecycle"] and row.get("lifecycle"):
            b["lifecycle"] = str(row["lifecycle"])
        if not b["sample_title"] and (row.get("local_name") or row.get("title")):
            b["sample_title"] = str(row.get("local_name") or row.get("title"))[:80]

    catalog_lines = [
        {
            "code": b["code"],
            "total_skus": b["total_skus"],
            "active_skus": b["active_skus"],
            "marketplaces": sorted(b["marketplaces"]),
            "lifecycle": b["lifecycle"],
            "sample_title": b["sample_title"],
            "already_registered": b["already_registered"],
        }
        for b in sorted(line_buckets.values(), key=lambda x: (-x["active_skus"], -x["total_skus"], x["code"]))
    ]
    return {"folders": folders, "catalog_lines": catalog_lines}


def get_launch_workbench(
    launch_store: LaunchWorkflowStore,
    catalog_store: CatalogStore,
    *,
    root_dir: Path | str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return full guided Step 1-8 workflow state, artifact checks, chat threads, and import candidates."""
    root = _launch_root(root_dir)
    if force_refresh:
        with _CACHE_LOCK:
            _CACHE_DATA.pop(str(root), None)

    registered = launch_store.list_projects(include_archived=False)
    live_by_code = _compute_live_by_line(
        catalog_store,
        [(p["code"], p.get("linked_line") or p["code"]) for p in registered],
    )
    lingxing_docs = _read_lingxing_docs(root)

    projects_out: list[dict[str, Any]] = []
    for proj in registered:
        code_u = proj["code"].upper()
        spec = LaunchProjectSpec(
            code=code_u,
            name=proj["name"],
            folder=proj.get("folder") or "",
            stage_group="active" if proj.get("mode") == "optimize_existing" else "pending",
            workbook_hint=proj.get("workbook_hint") or "",
        )
        artifacts = _evaluate_project(spec, root, live_by_code, lingxing_docs)
        auto_by_id = {st["id"]: st for st in artifacts["steps"]}
        records = launch_store.get_step_records(code_u)
        all_msgs = launch_store.list_step_messages(code_u)
        msgs_by_step: dict[str, list[dict[str, Any]]] = {}
        for m in all_msgs:
            msgs_by_step.setdefault(m["step_id"], []).append(m)

        merged_steps: list[dict[str, Any]] = []
        for sdef in LAUNCH_STEP_DEFS:
            sid = sdef["id"]
            auto_st = auto_by_id.get(sid) or {}
            rec = records.get(sid) or {}
            step_msgs = msgs_by_step.get(sid) or []
            merged_steps.append({
                **sdef,
                "auto_status": auto_st.get("status", "pending"),
                "evidence": auto_st.get("evidence", ""),
                "gaps": auto_st.get("gaps", []),
                "status": rec.get("status", "pending"),
                "checked_items": rec.get("checked_items", []),
                "input_version": rec.get("input_version", ""),
                "output_summary": rec.get("output_summary", ""),
                "decision_note": rec.get("decision_note", ""),
                "pending_items": rec.get("pending_items", ""),
                "final_message_id": rec.get("final_message_id"),
                "updated_by": rec.get("updated_by", ""),
                "updated_at": rec.get("updated_at", ""),
                "messages": step_msgs,
            })

        approved_count = sum(1 for st in merged_steps if st["status"] == "approved")
        cur_id = proj.get("current_step_id") if proj.get("current_step_id") in STEP_DEF_BY_ID else "step1"
        cur_def = STEP_DEF_BY_ID[cur_id]
        projects_out.append({
            **proj,
            "folder_exists": artifacts["folder_exists"],
            "workbook": artifacts["workbook"],
            "sheets": artifacts["sheets"],
            "copy_preview": artifacts["copy_preview"],
            "media": artifacts["media"],
            "upload_files": artifacts["upload_files"],
            "lingxing_docs": artifacts["lingxing_docs"],
            "live": artifacts["live"],
            "steps": merged_steps,
            "approved_steps": approved_count,
            "auto_done_steps": artifacts["done_steps"],
            "done_steps": approved_count,
            "total_steps": len(merged_steps),
            "current_step_id": cur_id,
            "current_step": cur_def["code"],
            "current_step_title": cur_def["title"],
            "gap_count": artifacts["gap_count"],
            "category_hints": resolve_project_category_profile(proj),
        })

    candidates = list_import_candidates(launch_store, catalog_store, root_dir=root)
    archived_projects = [p for p in launch_store.list_projects(include_archived=True) if p.get("archived")]
    return {
        "root": str(root),
        "root_exists": root.is_dir(),
        "llm": get_launch_llm_config(),
        "step_defs": list(LAUNCH_STEP_DEFS),
        "projects": projects_out,
        "archived_projects": archived_projects,
        "candidates": candidates,
        "summary": {
            "total": len(projects_out),
            "new_launch": sum(1 for p in projects_out if p.get("mode") == "new_launch"),
            "optimize_existing": sum(1 for p in projects_out if p.get("mode") == "optimize_existing"),
            "completed": sum(1 for p in projects_out if p["approved_steps"] == p["total_steps"]),
            "live_linked": sum(1 for p in projects_out if p["live"]["total"] > 0),
        },
    }


def resolve_project_workbook_file(root: Path, proj: dict[str, Any]) -> Path:
    folder_clean = _validate_single_folder_name(str(proj.get("folder") or ""))
    folder_path = (root / folder_clean).resolve()
    spec = LaunchProjectSpec(
        code=str(proj.get("code") or "").upper(),
        name=str(proj.get("name") or ""),
        folder=folder_clean,
        stage_group="active" if proj.get("mode") == "optimize_existing" else "pending",
        workbook_hint=str(proj.get("workbook_hint") or ""),
    )
    wb_path = _pick_main_workbook(folder_path, spec)
    if wb_path is None:
        raise FileNotFoundError("未找到项目运营表")
    resolved = wb_path.resolve()
    if not resolved.is_relative_to(folder_path) or not resolved.is_file():
        raise FileNotFoundError("未找到项目运营表")
    return resolved


def _find_aplus_dir(folder_path: Path) -> Path | None:
    pic_dir = folder_path / "图片"
    if not pic_dir.is_dir():
        return None
    direct = pic_dir / "A+"
    if direct.is_dir():
        return direct
    for sub in sorted(pic_dir.iterdir()):
        if sub.is_dir() and "A+" in sub.name.upper():
            return sub
    return None


_APLUS_PREVIEW_EXTS = {".html", ".htm", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".css", ".js", ".csv", ".md"}


def resolve_project_aplus_preview_file(root: Path, proj: dict[str, Any], rel_path: str) -> Path:
    folder_clean = _validate_single_folder_name(str(proj.get("folder") or ""))
    aplus_dir = _find_aplus_dir((root / folder_clean).resolve())
    if aplus_dir is None:
        raise FileNotFoundError("未找到 A+ 目录")
    aplus_root = aplus_dir.resolve()
    rel_clean = (rel_path or "").strip().lstrip("/")
    if not rel_clean:
        rel_clean = "双端预览.html"
    if "\\" in rel_clean or "\x00" in rel_clean:
        raise ValueError("非法的预览路径")
    parts = Path(rel_clean).parts
    if not parts or any(p in {"", ".", ".."} or p.startswith(".") or p.startswith("~$") for p in parts):
        raise ValueError("非法的预览路径")
    target = (aplus_root / rel_clean).resolve()
    if not target.is_relative_to(aplus_root):
        raise ValueError("预览路径超出允许范围")
    if not target.is_file():
        raise FileNotFoundError("未找到指定 A+ 预览文件")
    if target.suffix.lower() not in _APLUS_PREVIEW_EXTS:
        raise ValueError("不支持的预览文件类型")
    return target


def render_fallback_aplus_preview_html(aplus: dict[str, Any], proj: dict[str, Any]) -> str:
    import html as _html

    code = _html.escape(str(proj.get("code") or ""))
    name = _html.escape(str(proj.get("name") or ""))
    dir_rel = str(aplus.get("dir_rel") or "A+").strip("/")
    prefix = f"{dir_rel}/" if dir_rel else ""

    def _to_aplus_rel(rel_from_pic: str) -> str:
        s = str(rel_from_pic or "").lstrip("/")
        if prefix and s.startswith(prefix):
            s = s[len(prefix):]
        return s

    mods_js = []
    for m in aplus.get("modules") or []:
        pc_rel = _to_aplus_rel(m.get("pc_rel_path") or "")
        ph_rel = _to_aplus_rel(m.get("phone_rel_path") or "")
        if not pc_rel and not ph_rel:
            continue
        mods_js.append({
            "code": str(m.get("code") or ""),
            "title": str(m.get("title") or ""),
            "pc": pc_rel,
            "phone": ph_rel,
            "alt": str(m.get("alt_text") or ""),
        })
    mods_json = json.dumps(mods_js, ensure_ascii=False)
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{code} · {name} A+ 双端预览</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#e9edef;color:#152b36;font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
header{{position:sticky;top:0;z-index:5;display:flex;align-items:center;justify-content:center;gap:18px;height:54px;background:#fff;border-bottom:1px solid #dee6e9;padding:0 16px}}
header .seg{{display:flex;gap:3px;background:#edf2f4;padding:3px;border-radius:8px}}
header button{{border:0;background:transparent;padding:5px 14px;border-radius:6px;cursor:pointer;font:inherit}}
header button.active{{background:#152b36;color:#fff;font-weight:600}}
main{{width:100%;max-width:1464px;margin:0 auto;background:#fff}}
main.phone{{max-width:430px}}
img{{display:block;width:100%;height:auto}}
</style></head>
<body>
<header><strong>{code} · {name} A+ 双端预览</strong><div class="seg"><button id="b-pc" class="active" onclick="setMode(0)">电脑端 (1464×600)</button><button id="b-ph" onclick="setMode(1)">手机端 (1200×900)</button></div></header>
<main id="main"></main>
<script>
const MODS={mods_json};
const main=document.getElementById('main');
function setMode(ph){{
  document.getElementById('b-pc').classList.toggle('active',!ph);
  document.getElementById('b-ph').classList.toggle('active',!!ph);
  main.classList.toggle('phone',!!ph);
  main.innerHTML='';
  for(const m of MODS){{
    const src=ph?(m.phone||m.pc):(m.pc||m.phone);
    if(!src)continue;
    const im=document.createElement('img');
    im.src=encodeURI(src);
    im.alt=m.alt||m.title||m.code;
    im.title=m.code+' · '+(m.title||'');
    main.appendChild(im);
  }}
}}
setMode(0);
</script></body></html>"""


def resolve_project_artifact_file(
    root: Path,
    proj: dict[str, Any],
    kind: str,
    filename: str,
) -> Path:
    kind_clean = (kind or "").strip().lower()
    if kind_clean not in {"upload", "lingxing", "aplus"}:
        raise ValueError("不支持的文件类型")
    name_clean = _validate_single_folder_name(filename)
    if name_clean.startswith(".") or name_clean.startswith("~$"):
        raise ValueError("非法的产物文件名")

    if kind_clean == "upload":
        folder_clean = _validate_single_folder_name(str(proj.get("folder") or ""))
        base_dir = (root / folder_clean / "批量上传").resolve()
    elif kind_clean == "aplus":
        folder_clean = _validate_single_folder_name(str(proj.get("folder") or ""))
        aplus_dir = _find_aplus_dir((root / folder_clean).resolve())
        if aplus_dir is None:
            raise FileNotFoundError("未找到 A+ 目录")
        base_dir = aplus_dir.resolve()
    else:
        base_dir = (root / "领星文档").resolve()
        code_lower = str(proj.get("code") or "").strip().lower()
        name_lower = name_clean.lower()
        if not name_lower.startswith(code_lower) or (
            len(name_lower) > len(code_lower) and name_lower[len(code_lower)].isdigit()
        ):
            raise ValueError("该领星文档与当前项目代号不匹配")

    target = (base_dir / name_clean).resolve()
    if not target.is_relative_to(base_dir):
        raise ValueError("文件路径超出允许范围")
    if not target.is_file():
        raise FileNotFoundError("未找到指定产物文件")
    return target


def render_project_report_markdown(project_full: dict[str, Any]) -> str:
    code = str(project_full.get("code") or "")
    name = str(project_full.get("name") or "")
    mode_label = "现有商品优化" if project_full.get("mode") == "optimize_existing" else "新品上新"
    live = project_full.get("live") or {"total": 0, "active": 0, "paired": 0}
    lines: list[str] = [
        f"# {code} · {name} — Step 1–8 工作流验收报告",
        "",
        "## 项目立项信息",
        f"- **工作流模式**：{mode_label} (`{project_full.get('mode', '')}`)",
        f"- **品牌 / 店铺 / 站点**：{project_full.get('brand', '')} / {project_full.get('store_name', '')} / {project_full.get('marketplace', '')}",
        f"- **文案语言 / 履约方式**：{project_full.get('language', '')} / {project_full.get('fulfillment', '')}",
        f"- **预计类目 / 变体主题**：{project_full.get('category') or '—'} / {project_full.get('variation_theme') or '—'}",
        f"- **负责人 / 目录 / 运营表**：{project_full.get('owner') or '—'} / `{project_full.get('folder') or '—'}` / `{project_full.get('workbook') or '未建'}`",
        f"- **在库 SKU 联动**：总计 {live.get('total', 0)}（Active {live.get('active', 0)} · 领星已配对 {live.get('paired', 0)}）",
        f"- **总体进度**：已验收 {project_full.get('approved_steps', 0)}/{project_full.get('total_steps', 9)} · 产物就绪 {project_full.get('auto_done_steps', 0)}/{project_full.get('total_steps', 9)}",
        "",
        "## Step 1–8 进度总览",
        "| 步骤 | 名称 | 人工验收状态 | 自动产物状态 | 产物核验 | 缺口 |",
        "|---|---|---|---|---|---|",
    ]
    for st in project_full.get("steps") or []:
        gaps_txt = "；".join(st.get("gaps") or []) or "无"
        ev_txt = str(st.get("evidence") or "—").replace("|", "\\|")
        lines.append(
            f"| {st.get('code', '')} | {st.get('title', '')} | {st.get('status', 'pending')} | "
            f"{st.get('auto_status', 'pending')} | {ev_txt} | {gaps_txt} |"
        )

    lines.append("")
    lines.append("## 各步骤验收详情与多轮定稿记录")
    for st in project_full.get("steps") or []:
        lines.extend([
            "",
            f"### {st.get('code', '')} · {st.get('title', '')}",
            f"- **验收状态**：`{st.get('status', 'pending')}`（更新：{st.get('updated_at') or '未保存'} {st.get('updated_by') or ''}）",
            f"- **输入版本**：{st.get('input_version') or '—'}",
            f"- **定稿产出摘要**：{st.get('output_summary') or '—'}",
            f"- **确认结论**：{st.get('decision_note') or '—'}",
            f"- **待补项 / 影响步骤**：{st.get('pending_items') or '—'}",
        ])
        checked = set(st.get("checked_items") or [])
        chk_defs = st.get("checklist") or []
        if chk_defs:
            lines.append("- **验收清单**：")
            for c in chk_defs:
                mark = "x" if c.get("key") in checked else " "
                lines.append(f"  - [{mark}] {c.get('label', '')}")
        msgs = st.get("messages") or []
        if msgs:
            lines.append("- **多轮打磨与版本记录**：")
            for m in msgs:
                role = m.get("role")
                v_lbl = m.get("version_label") or ""
                star = " ★ 最终定稿" if m.get("is_final") else ""
                who = f"候选版 {v_lbl}{star}".strip() if role == "assistant" else f"用户意见 ({m.get('created_by') or ''})"
                lines.append(f"  - **{who}** [{m.get('created_at') or ''}]:")
                for ln in str(m.get("content") or "").splitlines():
                    lines.append(f"    > {ln}")
    lines.append("")
    return "\n".join(lines)


def build_project_export_zip(
    root: Path,
    project_full: dict[str, Any],
    *,
    scope: str = "all",
    media_group: str = "all",
) -> bytes:
    scope_clean = (scope or "all").strip().lower()
    if scope_clean not in {"all", "media"}:
        raise ValueError("导出范围仅支持 all 或 media")
    grp_clean = (media_group or "all").strip().lower()
    if grp_clean not in {"all", "main", "sub", "aplus", "other"}:
        raise ValueError("图片分组仅支持 all / main / sub / aplus / other")

    code = str(project_full.get("code") or "PROJECT").upper()
    folder_name = str(project_full.get("folder") or "").strip()
    folder_path: Path | None = None
    if folder_name:
        folder_clean = _validate_single_folder_name(folder_name)
        cand_dir = (root / folder_clean).resolve()
        if cand_dir.is_relative_to(root.resolve()) and cand_dir.is_dir():
            folder_path = cand_dir

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if scope_clean == "all":
            md_text = render_project_report_markdown(project_full)
            zf.writestr(f"工作流验收报告_{code}.md", md_text.encode("utf-8"))
            zf.writestr(
                f"workflow_state_{code}.json",
                json.dumps(project_full, ensure_ascii=False, indent=2).encode("utf-8"),
            )
            if folder_path is not None:
                try:
                    wb_path = resolve_project_workbook_file(root, project_full)
                    zf.write(wb_path, arcname=wb_path.name)
                except FileNotFoundError:
                    pass
                upload_dir = folder_path / "批量上传"
                if upload_dir.is_dir():
                    for p in sorted(upload_dir.iterdir()):
                        if p.is_file() and not p.name.startswith(".") and not p.name.startswith("~$"):
                            zf.write(p, arcname=f"批量上传/{p.name}")
            for lx_name in project_full.get("lingxing_docs") or []:
                try:
                    lx_path = resolve_project_artifact_file(root, project_full, "lingxing", lx_name)
                    zf.write(lx_path, arcname=f"领星文档/{lx_path.name}")
                except (ValueError, FileNotFoundError):
                    continue

        if folder_path is not None:
            pic_dir = folder_path / "图片"
            if pic_dir.is_dir():
                for p in sorted(pic_dir.rglob("*")):
                    if not p.is_file() or p.name.startswith(".") or p.name.startswith("~$"):
                        continue
                    if p.suffix.lower() not in _IMAGE_EXTS:
                        continue
                    rel = p.relative_to(pic_dir)
                    if scope_clean == "media" and grp_clean != "all":
                        if _classify_media_group(rel.parts, p.name) != grp_clean:
                            continue
                    zf.write(p, arcname=f"图片/{rel.as_posix()}")

    return buf.getvalue()


def _read_sheet_tables(
    wb_path: Path | None,
    candidates: tuple[str, ...],
    max_rows: int = 200,
) -> list[dict[str, Any]]:
    if wb_path is None or not wb_path.is_file():
        return []
    tables: list[dict[str, Any]] = []
    wb = None
    try:
        wb = openpyxl.load_workbook(wb_path, read_only=True, data_only=True)
        matched_names: list[str] = []
        seen: set[str] = set()
        for cand in candidates:
            for name in wb.sheetnames:
                if name in seen:
                    continue
                if name == cand or cand in name:
                    seen.add(name)
                    matched_names.append(name)

        for name in matched_names:
            ws = wb[name]
            raw_rows: list[tuple[Any, ...]] = []
            for row in ws.iter_rows(values_only=True):
                raw_rows.append(row)
            if not raw_rows:
                continue
            header_raw = raw_rows[0]
            active_cols = [
                idx for idx, v in enumerate(header_raw)
                if v is not None and str(v).strip() != ""
            ]
            if not active_cols:
                max_len = max((len(r) for r in raw_rows[:20]), default=0)
                active_cols = list(range(min(max_len, 16)))
            headers = [
                (str(header_raw[idx]).strip() if idx < len(header_raw) and header_raw[idx] is not None else f"列{idx + 1}")
                for idx in active_cols
            ]
            rows_out: list[list[str]] = []
            total_non_empty = 0
            skipped_rows = 0
            is_sku_sheet = name.strip().upper() == "SKU"
            msku_pos = -1
            has_any_msku = False
            if is_sku_sheet:
                for pos, h_txt in enumerate(headers):
                    hu = h_txt.strip().upper()
                    if hu in {"MSKU", "SKU"} or "MSKU" in hu:
                        msku_pos = pos
                        break
                if msku_pos >= 0:
                    msku_raw_idx = active_cols[msku_pos]
                    has_any_msku = any(
                        msku_raw_idx < len(r) and r[msku_raw_idx] is not None and str(r[msku_raw_idx]).strip() != ""
                        for r in raw_rows[1:]
                    )
            seen_sku_data = False
            seen_blank_after_sku = False
            for raw in raw_rows[1:]:
                vals = []
                non_empty_cells = 0
                for idx in active_cols:
                    cell = raw[idx] if idx < len(raw) else None
                    s = str(cell).strip() if cell is not None else ""
                    if s:
                        non_empty_cells += 1
                        if len(s) > 2000:
                            s = s[:2000] + "…"
                    vals.append(s)
                if non_empty_cells == 0:
                    if is_sku_sheet and seen_sku_data:
                        seen_blank_after_sku = True
                    continue
                if is_sku_sheet:
                    if has_any_msku and msku_pos >= 0:
                        if not vals[msku_pos]:
                            skipped_rows += 1
                            continue
                    else:
                        if seen_blank_after_sku or non_empty_cells < 2:
                            skipped_rows += 1
                            continue
                    seen_sku_data = True
                total_non_empty += 1
                if len(rows_out) < max_rows:
                    rows_out.append(vals)
            tables.append({
                "name": name,
                "headers": headers,
                "rows": rows_out,
                "total_rows": total_non_empty,
                "skipped_rows": skipped_rows,
            })
    except Exception:
        pass
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass
    return tables


def _find_intake_workbook(folder_path: Path) -> Path | None:
    if not folder_path.is_dir():
        return None
    candidates: list[Path] = []
    skip_dirs = {"node_modules", "99_归档", ".git", "__pycache__"}
    for cur_root, dirnames, filenames in os.walk(folder_path):
        rel_parts = Path(cur_root).relative_to(folder_path).parts
        if len(rel_parts) > 3:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        for fn in filenames:
            if fn.startswith("~$") or not fn.lower().endswith(".xlsx"):
                continue
            if "上新资料表" in fn and "空白模板" not in fn:
                candidates.append(Path(cur_root) / fn)
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _parse_intake_workbook_obj(wb: Any) -> dict[int, dict[str, str]]:
    if "上新资料表" in wb.sheetnames:
        ws = wb["上新资料表"]
    elif "资料表" in wb.sheetnames:
        ws = wb["资料表"]
    else:
        ws = wb[wb.sheetnames[0]]
    seq_col = -1
    val_col = -1
    note_col = -1
    header_row_idx = -1
    rows = list(ws.iter_rows(values_only=True))
    for idx, r in enumerate(rows[:10]):
        texts = [str(v).strip() if v is not None else "" for v in r]
        if "序号" in texts and any("填写" in t for t in texts):
            header_row_idx = idx
            seq_col = texts.index("序号")
            for ci, t in enumerate(texts):
                if "填写" in t and val_col < 0:
                    val_col = ci
                elif "核对提示" in t and note_col < 0:
                    note_col = ci
            break
    if header_row_idx < 0 or seq_col < 0 or val_col < 0:
        return {}
    out: dict[int, dict[str, str]] = {}
    for r in rows[header_row_idx + 1 :]:
        raw_seq = r[seq_col] if seq_col < len(r) else None
        if raw_seq is None:
            continue
        try:
            seq_num = int(str(raw_seq).strip())
        except ValueError:
            continue
        val = str(r[val_col]).strip() if val_col < len(r) and r[val_col] is not None else ""
        note = str(r[note_col]).strip() if note_col >= 0 and note_col < len(r) and r[note_col] is not None else ""
        out[seq_num] = {"value": val, "note": note}
    return out


def _read_intake_excel(xlsx_path: Path | None) -> dict[int, dict[str, str]]:
    if xlsx_path is None or not xlsx_path.is_file():
        return {}
    wb = None
    try:
        wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
        return _parse_intake_workbook_obj(wb)
    except Exception:
        return {}
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass


def parse_intake_excel_bytes(data: bytes) -> dict[str, str]:
    if not data:
        raise ValueError("上传的 Excel 文件为空")
    wb = None
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        parsed = _parse_intake_workbook_obj(wb)
    except ValueError:
        raise
    except Exception:
        raise ValueError("无法解析 Excel 文件，请确认上传的是有效的 .xlsx 上新资料表") from None
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass
    if not parsed:
        raise ValueError("未在 Excel 中识别到「序号」和「填写」表头，请使用标准资料表模板")
    seq_to_id = {int(f["seq"]): str(f["id"]) for f in LAUNCH_INTAKE_FIELDS}
    values: dict[str, str] = {}
    for seq_num, rec in parsed.items():
        fid = seq_to_id.get(seq_num)
        if fid:
            values[fid] = rec.get("value", "")
    return values


def _read_intake_from_main_workbook(wb_path: Path | None) -> tuple[dict[int, dict[str, str]], str]:
    if wb_path is None or not wb_path.is_file():
        return {}, ""
    wb = None
    try:
        wb = openpyxl.load_workbook(wb_path, read_only=True, data_only=True)
        for sname in ("上新资料表", "资料表"):
            if sname in wb.sheetnames:
                parsed = _parse_intake_workbook_obj(wb)
                if parsed:
                    return parsed, sname
        return {}, ""
    except Exception:
        return {}, ""
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass


def _workbook_has_rich_or_external_links(wb_path: Path) -> bool:
    try:
        with zipfile.ZipFile(wb_path, "r") as zf:
            for name in zf.namelist():
                nl = name.lower()
                if "richdata" in nl or "externallinks" in nl:
                    return True
    except Exception:
        return True
    return False


def get_project_intake(
    launch_store: LaunchWorkflowStore,
    proj: dict[str, Any],
    *,
    root_dir: Path | str | None = None,
) -> dict[str, Any]:
    root = _launch_root(root_dir)
    folder_name = str(proj.get("folder") or "").strip()
    folder_path = (root / folder_name) if folder_name else Path("")
    spec = LaunchProjectSpec(
        code=proj["code"],
        name=proj["name"],
        folder=folder_name,
        stage_group="active" if proj.get("mode") == "optimize_existing" else "pending",
        workbook_hint=str(proj.get("workbook_hint") or ""),
    )
    main_wb = _pick_main_workbook(folder_path, spec) if folder_name else None
    excel_map, main_sheet = _read_intake_from_main_workbook(main_wb)
    intake_wb = None
    rel_source = ""
    if excel_map and main_wb is not None:
        rel_source = f"{main_wb.name} ({main_sheet})"
    else:
        intake_wb = _find_intake_workbook(folder_path) if folder_name else None
        excel_map = _read_intake_excel(intake_wb)
    saved_map = launch_store.get_intake_values(proj["code"])

    prefill_map: dict[str, str] = {
        "f01": str(proj.get("name") or "").strip(),
        "f02": str(proj.get("code") or "").strip(),
        "f03": f"{str(proj.get('brand') or 'HowGo').strip()} / {str(proj.get('marketplace') or 'US').strip()}",
        "f04": "全新" if proj.get("mode") == "new_launch" else "现有商品优化",
        "f05": str(proj.get("workbook_hint") or f"{proj.get('code')}.xlsx").strip(),
    }

    items: list[dict[str, Any]] = []
    groups: list[str] = []
    seen_groups: set[str] = set()
    filled_total = 0
    required_total = 0
    required_filled = 0

    for fdef in LAUNCH_INTAKE_FIELDS:
        fid = str(fdef["id"])
        seq = int(fdef["seq"])
        grp = str(fdef["group"])
        if grp not in seen_groups:
            seen_groups.add(grp)
            groups.append(grp)
        ex_rec = excel_map.get(seq, {})
        db_rec = saved_map.get(fid)
        excel_val = ex_rec.get("value", "")
        prefill_val = prefill_map.get(fid, "")
        if db_rec is not None:
            val = db_rec["value"]
            upd_by = db_rec.get("updated_by", "")
        elif excel_val:
            val = excel_val
            upd_by = "Excel"
        else:
            val = prefill_val
            upd_by = "立项预填" if prefill_val else ""
        is_filled = bool(val.strip())
        if is_filled:
            filled_total += 1
        if fdef["level"] == "必填":
            required_total += 1
            if is_filled:
                required_filled += 1
        items.append({
            "id": fid,
            "seq": seq,
            "group": grp,
            "label": fdef["label"],
            "level": fdef["level"],
            "hint": fdef["hint"],
            "used_in": fdef["used_in"],
            "value": val,
            "excel_value": excel_val,
            "note": ex_rec.get("note", ""),
            "updated_by": upd_by,
            "updated_at": db_rec.get("updated_at", "") if db_rec else "",
        })

    if not rel_source and intake_wb is not None and folder_name:
        try:
            rel_source = intake_wb.relative_to(folder_path).as_posix()
        except ValueError:
            rel_source = intake_wb.name

    return {
        "code": proj["code"],
        "total": len(items),
        "filled_total": filled_total,
        "required_total": required_total,
        "required_filled": required_filled,
        "source_file": rel_source,
        "groups": groups,
        "items": items,
    }


def build_intake_workbook_bytes(intake_payload: dict[str, Any], proj: dict[str, Any]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "上新资料表"
    _populate_intake_worksheet(
        ws,
        list(intake_payload.get("items") or []),
        str(proj.get("code") or ""),
        str(proj.get("name") or ""),
    )
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def sync_intake_workbook_to_disk(
    root: Path,
    proj: dict[str, Any],
    intake_payload: dict[str, Any],
) -> str:
    folder_name = str(proj.get("folder") or "").strip()
    if not folder_name:
        return ""
    folder_clean = _validate_single_folder_name(folder_name)
    folder_path = (root / folder_clean).resolve()
    if not folder_path.is_relative_to(root.resolve()) or not folder_path.is_dir():
        return ""

    spec = LaunchProjectSpec(
        code=proj["code"],
        name=proj["name"],
        folder=folder_clean,
        stage_group="active" if proj.get("mode") == "optimize_existing" else "pending",
        workbook_hint=str(proj.get("workbook_hint") or ""),
    )
    main_wb = _pick_main_workbook(folder_path, spec)
    items = list(intake_payload.get("items") or [])
    if main_wb is not None and main_wb.is_file() and not _workbook_has_rich_or_external_links(main_wb):
        wb = openpyxl.load_workbook(main_wb)
        try:
            target_sheet = "上新资料表" if "上新资料表" in wb.sheetnames else ("资料表" if "资料表" in wb.sheetnames else "")
            if target_sheet:
                idx = wb.sheetnames.index(target_sheet)
                wb.remove(wb[target_sheet])
                ws = wb.create_sheet(target_sheet, idx)
            else:
                target_sheet = "上新资料表"
                ws = wb.create_sheet(target_sheet, 0)
            _populate_intake_worksheet(ws, items, str(proj.get("code") or ""), str(proj.get("name") or ""))
            tmp_main = folder_path / f".~tmp_{main_wb.name}"
            wb.save(tmp_main)
        finally:
            wb.close()
        os.replace(tmp_main, main_wb)
        return f"{main_wb.name} ({target_sheet})"

    filename = f"第1步_上新资料表_{proj['code']}.xlsx"
    target = (folder_path / filename).resolve()
    if not target.is_relative_to(folder_path):
        return ""
    tmp_path = folder_path / f".~tmp_{filename}"
    data = build_intake_workbook_bytes(intake_payload, proj)
    tmp_path.write_bytes(data)
    os.replace(tmp_path, target)
    return filename


_SKU_NUMERIC_COLS = frozenset({
    "重量lb", "成本RMB", "头程RMB", "成本", "头程", "申报价", "原价", "折扣",
    "售价", "佣金", "FBA尾程", "入仓费W", "余额", "毛利", "毛利率",
})


def _coerce_sku_cell(header: str, raw_val: Any) -> Any:
    if raw_val is None:
        return None
    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        return raw_val
    s = str(raw_val).strip()
    if not s:
        return None
    if header in _SKU_NUMERIC_COLS:
        try:
            return float(s)
        except ValueError:
            return s
    return s


def save_project_sku_rows(
    root: Path,
    proj: dict[str, Any],
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    folder_name = str(proj.get("folder") or "").strip()
    if not folder_name:
        raise FileNotFoundError("请先初始化项目目录与运营表")
    folder_clean = _validate_single_folder_name(folder_name)
    folder_path = (root / folder_clean).resolve()
    if not folder_path.is_relative_to(root.resolve()) or not folder_path.is_dir():
        raise FileNotFoundError("请先初始化项目目录与运营表")

    spec = LaunchProjectSpec(
        code=proj["code"],
        name=proj["name"],
        folder=folder_clean,
        stage_group="active" if proj.get("mode") == "optimize_existing" else "pending",
        workbook_hint=str(proj.get("workbook_hint") or ""),
    )
    wb_path = _pick_main_workbook(folder_path, spec)
    if wb_path is None or not wb_path.is_file():
        raise FileNotFoundError("未找到项目运营表，请先点击「初始化目录/运营表」")
    if _workbook_has_rich_or_external_links(wb_path):
        raise ValueError("该运营表包含单元格内嵌图或外部链接公式，为防止损坏原表格式，请下载运营表在本地 Excel 修改后再上传")

    if len(rows) > 500:
        raise ValueError("单次最多保存 500 行 SKU")

    cleaned_rows: list[dict[str, Any]] = []
    seen_mskus: set[str] = set()
    for r in rows:
        if not isinstance(r, dict):
            continue
        norm: dict[str, Any] = {str(k).strip(): v for k, v in r.items() if str(k).strip()}
        msku_val = str(norm.get("MSKU") or "").strip()
        name_val = str(norm.get("品名") or "").strip()
        if not msku_val and not name_val:
            continue
        if msku_val:
            mu = msku_val.upper()
            if mu in seen_mskus:
                raise ValueError(f"存在重复 MSKU: {msku_val}")
            seen_mskus.add(mu)
        cleaned_rows.append(norm)

    wb = openpyxl.load_workbook(wb_path)
    try:
        if "SKU" in wb.sheetnames:
            ws = wb["SKU"]
        else:
            idx = 1 if ("上新资料表" in wb.sheetnames or "资料表" in wb.sheetnames) else 0
            ws = wb.create_sheet("SKU", idx)
            _populate_sku_worksheet(ws)

        headers = [
            str(ws.cell(1, ci).value).strip()
            for ci in range(1, ws.max_column + 1)
            if ws.cell(1, ci).value is not None and str(ws.cell(1, ci).value).strip() != ""
        ]
        if not headers:
            _populate_sku_worksheet(ws)
            headers = list(DEFAULT_SKU_HEADERS)

        existing_by_msku: dict[str, dict[str, Any]] = {}
        msku_col_idx = headers.index("MSKU") if "MSKU" in headers else -1
        for r_idx in range(2, ws.max_row + 1):
            row_dict = {
                headers[ci - 1]: ws.cell(r_idx, ci).value
                for ci in range(1, len(headers) + 1)
            }
            if msku_col_idx >= 0:
                mk = str(row_dict.get("MSKU") or "").strip().upper()
                if mk:
                    existing_by_msku[mk] = row_dict

        if ws.max_row >= 2:
            ws.delete_rows(2, ws.max_row - 1)

        for norm in cleaned_rows:
            mk = str(norm.get("MSKU") or "").strip().upper()
            merged = dict(existing_by_msku.get(mk, {})) if mk else {}
            merged.update(norm)
            if "产品展示尺寸in" in headers and "包装尺寸in" not in headers and "包装尺寸in" in norm:
                merged["产品展示尺寸in"] = norm["包装尺寸in"]
            elif "包装尺寸in" in headers and "产品展示尺寸in" not in headers and "产品展示尺寸in" in norm:
                merged["包装尺寸in"] = norm["产品展示尺寸in"]
            ws.append([_coerce_sku_cell(h, merged.get(h)) for h in headers])

        tmp_path = folder_path / f".~tmp_{wb_path.name}"
        wb.save(tmp_path)
    finally:
        wb.close()
    os.replace(tmp_path, wb_path)

    with _CACHE_LOCK:
        _CACHE_DATA.clear()
    return {"workbook": wb_path.name, "saved_rows": len(cleaned_rows)}


def upload_project_workbook(
    root: Path,
    proj: dict[str, Any],
    raw_bytes: bytes,
) -> dict[str, Any]:
    if not raw_bytes or len(raw_bytes) > 25 * 1024 * 1024:
        raise ValueError("请上传 25MB 以内的有效 .xlsx 运营表文件")

    wb = None
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True)
        sheet_names = list(wb.sheetnames)
    except Exception:
        raise ValueError("无法解析 .xlsx 文件，请确认上传的是有效的 Excel 运营表") from None
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass
    if not sheet_names:
        raise ValueError("上传的 Excel 文件没有任何工作表")

    folder_name = str(proj.get("folder") or "").strip()
    if not folder_name:
        raise FileNotFoundError("请先初始化项目目录")
    folder_clean = _validate_single_folder_name(folder_name)
    folder_path = (root / folder_clean).resolve()
    if not folder_path.is_relative_to(root.resolve()) or not folder_path.is_dir():
        raise FileNotFoundError("请先初始化项目目录")

    spec = LaunchProjectSpec(
        code=proj["code"],
        name=proj["name"],
        folder=folder_clean,
        stage_group="active" if proj.get("mode") == "optimize_existing" else "pending",
        workbook_hint=str(proj.get("workbook_hint") or ""),
    )
    existing_wb = _pick_main_workbook(folder_path, spec)
    if existing_wb is not None and existing_wb.is_file():
        target = existing_wb
    else:
        hint = str(proj.get("workbook_hint") or "").strip()
        fname = _validate_single_folder_name(hint) if hint and hint.lower().endswith(".xlsx") else f"{proj['code']}.xlsx"
        target = (folder_path / fname).resolve()
    if not target.is_relative_to(folder_path):
        raise ValueError("运营表路径超出允许范围")

    backup_rel = ""
    if target.is_file():
        archive_dir = folder_path / "99_归档"
        archive_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = archive_dir / f"{target.stem}_backup_{ts}{target.suffix}"
        backup_path.write_bytes(target.read_bytes())
        backup_rel = backup_path.relative_to(folder_path).as_posix()

    tmp_path = folder_path / f".~tmp_{target.name}"
    tmp_path.write_bytes(raw_bytes)
    os.replace(tmp_path, target)

    with _CACHE_LOCK:
        _CACHE_DATA.clear()
    return {"workbook": target.name, "backup_file": backup_rel, "sheets": sheet_names}


_APLUS_IMG_NAME_RE = re.compile(
    r"^M(\d+)(?:-(\d{2}))?-(.+)-(pc|phone)$",
    re.IGNORECASE,
)


def _build_step8_aplus_payload(folder_path: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    empty_payload: dict[str, Any] = {
        "exists": False,
        "dir_rel": "",
        "desktop_waterfall": "",
        "mobile_grid": "",
        "has_html_preview": False,
        "asins": [],
        "stats": {"modules": 0, "pc_images": 0, "mobile_images": 0, "alt_filled": 0, "alt_total": 0},
        "modules": [],
        "manifest_table": None,
        "qa_markdown": "",
        "unmatched_media": [],
    }
    if not folder_path.is_dir():
        return empty_payload, []
    pic_dir = folder_path / "图片"
    aplus_dir = _find_aplus_dir(folder_path)
    if aplus_dir is None or not pic_dir.is_dir():
        return empty_payload, []

    all_imgs: list[dict[str, str]] = []
    by_name: dict[str, str] = {}
    desktop_waterfall = ""
    mobile_grid = ""
    for p in sorted(aplus_dir.rglob("*")):
        if not p.is_file() or p.name.startswith("~$") or p.suffix.lower() not in _IMAGE_EXTS:
            continue
        rel = p.relative_to(pic_dir).as_posix()
        nl = p.name.lower()
        if nl.startswith("_preview_desktop"):
            desktop_waterfall = rel
            continue
        if nl.startswith("_preview_mobile"):
            mobile_grid = rel
            continue
        all_imgs.append({"rel_path": rel, "name": p.name})
        by_name.setdefault(p.name.lower(), rel)

    companion_files: list[dict[str, str]] = []
    has_html_preview = False
    for fn in ("上传清单.csv", "模块与问答.md", "双端预览.html"):
        cand = aplus_dir / fn
        if cand.is_file():
            companion_files.append({"name": fn, "kind": "aplus"})
            if fn == "双端预览.html":
                has_html_preview = True

    qa_markdown = ""
    qa_path = aplus_dir / "模块与问答.md"
    if qa_path.is_file():
        try:
            qa_markdown = qa_path.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            qa_markdown = ""

    modules: list[dict[str, Any]] = []
    used_rel_paths: set[str] = set()
    asins_seen: list[str] = []
    manifest_table: dict[str, Any] | None = None

    csv_path = aplus_dir / "上传清单.csv"
    if csv_path.is_file():
        try:
            with csv_path.open("r", encoding="utf-8-sig", newline="", errors="replace") as fh:
                reader = list(csv.reader(fh))
            if reader:
                headers = [str(h).strip() for h in reader[0]]
                rows = [[str(c).strip() for c in r] for r in reader[1:] if any(str(c).strip() for c in r)]
                manifest_table = {"headers": headers, "rows": rows, "total_rows": len(rows)}

                def _pick_col(*patterns: str) -> int:
                    for pat in patterns:
                        for i, h in enumerate(headers):
                            if pat.lower() in h.lower():
                                return i
                    return -1

                c_order = _pick_col("模块顺序", "序号", "模块")
                c_type = _pick_col("类型", "module")
                c_tab = _pick_col("轮播标签", "子项", "tab")
                c_pc = _pick_col("pc", "电脑")
                c_phone = _pick_col("手机", "mobile", "phone")
                c_alt = _pick_col("alt")
                c_color = _pick_col("演示颜色", "颜色", "color")
                c_asin = _pick_col("asin")

                for idx, r in enumerate(rows, start=1):
                    def _val(ci: int) -> str:
                        return r[ci].strip() if 0 <= ci < len(r) else ""

                    pc_name = _val(c_pc)
                    phone_name = _val(c_phone)
                    pc_rel = by_name.get(pc_name.lower(), "") if pc_name else ""
                    phone_rel = by_name.get(phone_name.lower(), "") if phone_name else ""
                    if pc_rel:
                        used_rel_paths.add(pc_rel)
                    if phone_rel:
                        used_rel_paths.add(phone_rel)
                    raw_asin = _val(c_asin)
                    for a in re.findall(r"\bB0[A-Z0-9]{8}\b", raw_asin.upper()):
                        if a not in asins_seen:
                            asins_seen.append(a)
                    order_str = _val(c_order) or str(idx)
                    tab_str = _val(c_tab)
                    title_guess = tab_str or (pc_name.rsplit("-", 1)[0] if "-" in pc_name else f"M{order_str}")
                    modules.append({
                        "code": f"M{order_str}" if not order_str.upper().startswith("M") else order_str,
                        "order": order_str,
                        "type": _val(c_type) or "Premium Module",
                        "carousel_tab": tab_str,
                        "title": title_guess,
                        "pc_name": pc_name,
                        "pc_rel_path": pc_rel,
                        "phone_name": phone_name,
                        "phone_rel_path": phone_rel,
                        "alt_text": _val(c_alt),
                        "demo_color": _val(c_color),
                    })
        except Exception:
            pass

    auto_groups: dict[tuple[int, str, str], dict[str, Any]] = {}
    for im in all_imgs:
        if im["rel_path"] in used_rel_paths:
            continue
        stem = Path(im["name"]).stem
        m = _APLUS_IMG_NAME_RE.match(stem)
        if not m:
            continue
        m_num = int(m.group(1))
        sub_num = m.group(2) or ""
        topic = m.group(3).replace("-", " ").strip()
        side = m.group(4).lower()
        key = (m_num, sub_num, topic.lower())
        grp = auto_groups.setdefault(key, {
            "code": f"M{m_num}" + (f"-{sub_num}" if sub_num else ""),
            "order": str(m_num),
            "type": "Premium Navigation Carousel" if sub_num else "Premium Full Image",
            "carousel_tab": topic if sub_num else "",
            "title": topic,
            "pc_name": "",
            "pc_rel_path": "",
            "phone_name": "",
            "phone_rel_path": "",
            "alt_text": "",
            "demo_color": "",
        })
        if side == "pc":
            grp["pc_name"] = im["name"]
            grp["pc_rel_path"] = im["rel_path"]
        else:
            grp["phone_name"] = im["name"]
            grp["phone_rel_path"] = im["rel_path"]
        used_rel_paths.add(im["rel_path"])

    for key in sorted(auto_groups):
        modules.append(auto_groups[key])

    unmatched_media = [im for im in all_imgs if im["rel_path"] not in used_rel_paths]
    pc_count = sum(1 for m in modules if m.get("pc_rel_path"))
    phone_count = sum(1 for m in modules if m.get("phone_rel_path"))
    img_modules = [m for m in modules if m.get("pc_rel_path") or m.get("phone_rel_path")]
    alt_filled = sum(1 for m in img_modules if (m.get("alt_text") or "").strip())

    payload = {
        "exists": bool(modules or unmatched_media or desktop_waterfall or mobile_grid or companion_files),
        "dir_rel": aplus_dir.relative_to(pic_dir).as_posix(),
        "desktop_waterfall": desktop_waterfall,
        "mobile_grid": mobile_grid,
        "has_html_preview": has_html_preview,
        "asins": asins_seen,
        "stats": {
            "modules": len(modules),
            "pc_images": pc_count,
            "mobile_images": phone_count,
            "alt_filled": alt_filled,
            "alt_total": len(img_modules),
        },
        "modules": modules,
        "manifest_table": manifest_table,
        "qa_markdown": qa_markdown,
        "unmatched_media": unmatched_media,
    }
    return payload, companion_files


def _load_project_live_skus(catalog_store: CatalogStore, proj: dict[str, Any]) -> list[dict[str, Any]]:
    target_u = str(proj.get("linked_line") or proj.get("code") or "").strip().upper()
    if not target_u:
        return []
    out: list[dict[str, Any]] = []
    for r in catalog_store.query_skus(limit=5000)["items"]:
        row_line = str(r.get("product_line") or "").strip().upper()
        msku = str(r.get("msku") or "").strip().upper()
        if (
            row_line == target_u
            or msku == target_u
            or msku.startswith(target_u + "-")
            or msku.startswith("HG-" + target_u)
        ):
            out.append(r)
    return out


def get_launch_step_content(
    launch_store: LaunchWorkflowStore,
    catalog_store: CatalogStore,
    code: str,
    step_id: str,
    *,
    root_dir: Path | str | None = None,
) -> dict[str, Any]:
    if step_id not in STEP_IDS:
        raise ValueError(f"无效的步骤 ID: {step_id}")
    proj = launch_store.get_project(code)
    if not proj:
        raise KeyError(code)

    root = _launch_root(root_dir)
    folder_name = str(proj.get("folder") or "").strip()
    folder_path = (root / folder_name) if folder_name else Path("")
    spec = LaunchProjectSpec(
        code=proj["code"],
        name=proj["name"],
        folder=folder_name,
        stage_group="active" if proj.get("mode") == "optimize_existing" else "pending",
        workbook_hint=str(proj.get("workbook_hint") or ""),
    )
    wb_path = _pick_main_workbook(folder_path, spec) if folder_name else None
    wb_name = wb_path.name if wb_path else ""

    tables: list[dict[str, Any]] = []
    files: list[dict[str, str]] = []
    media_group = ""
    media_items: list[dict[str, str]] = []
    intake_payload: dict[str, Any] | None = None
    aplus_payload: dict[str, Any] | None = None

    if step_id == "step1":
        tables = _read_sheet_tables(wb_path, ("SKU",))
        media_group = "main"
        intake_payload = get_project_intake(launch_store, proj, root_dir=root)
    elif step_id == "step2":
        tables = _read_sheet_tables(wb_path, ("竞品",))
    elif step_id == "step3":
        tables = _read_sheet_tables(wb_path, ("关键词", "关键词精准", "关键词扩展", "否词", "否定词组", "投放ASIN", "ASIN进攻"))
    elif step_id == "step4":
        tables = _read_sheet_tables(wb_path, ("SKU", "竞品"))
    elif step_id == "step5":
        tables = _read_sheet_tables(wb_path, ("标题和亮点", "标题亮点", "标题", "五点", "长描述", "ST"))
    elif step_id == "step6_1":
        live_skus = _load_project_live_skus(catalog_store, proj)
        if live_skus:
            tables.append({
                "name": "Amazon 在库 SKU (SP-API)",
                "headers": ["站点", "ASIN", "父ASIN", "MSKU", "FNSKU", "状态", "售价", "FBA可售", "在途"],
                "rows": [
                    [
                        str(r.get("marketplace") or ""),
                        str(r.get("asin") or ""),
                        str(r.get("parent_asin") or ""),
                        str(r.get("msku") or ""),
                        str(r.get("fnsku") or ""),
                        str(r.get("listing_status") or ""),
                        "" if r.get("price") is None else f"{r.get('price')} {r.get('currency') or ''}".strip(),
                        str(r.get("fba_available") or 0),
                        str(r.get("fba_inbound") or 0),
                    ]
                    for r in live_skus[:200]
                ],
                "total_rows": len(live_skus),
            })
        upload_dir = folder_path / "批量上传"
        if folder_name and upload_dir.is_dir():
            for p in sorted(upload_dir.iterdir()):
                if p.is_file() and not p.name.startswith("~$") and p.suffix.lower() in {".xlsm", ".xlsx", ".csv", ".json"}:
                    files.append({"name": p.name, "kind": "upload"})
    elif step_id == "step6_2":
        live_skus = _load_project_live_skus(catalog_store, proj)
        if live_skus:
            tables.append({
                "name": "领星本地产品与配对",
                "headers": ["站点", "MSKU", "ASIN", "领星本地SKU", "本地品名", "采购成本(RMB)", "头程(USD)"],
                "rows": [
                    [
                        str(r.get("marketplace") or ""),
                        str(r.get("msku") or ""),
                        str(r.get("asin") or ""),
                        str(r.get("local_sku") or "—"),
                        str(r.get("local_name") or ""),
                        "" if r.get("cost_rmb") is None else str(r.get("cost_rmb")),
                        "" if r.get("freight_usd") is None else str(r.get("freight_usd")),
                    ]
                    for r in live_skus[:200]
                ],
                "total_rows": len(live_skus),
            })
        code_lower = proj["code"].lower()
        for name in _read_lingxing_docs(root):
            nl = name.lower()
            if nl.startswith(code_lower) and (len(nl) == len(code_lower) or not nl[len(code_lower)].isdigit()):
                files.append({"name": name, "kind": "lingxing"})
    elif step_id == "step7":
        media_group = "sub"
    elif step_id == "step8":
        media_group = "aplus"
        aplus_payload, aplus_files = _build_step8_aplus_payload(folder_path)
        files.extend(aplus_files)

    if media_group and folder_name:
        pic_dir = folder_path / "图片"
        if pic_dir.is_dir():
            all_items: list[dict[str, str]] = []
            for p in sorted(pic_dir.rglob("*")):
                if not p.is_file() or p.name.startswith("~$") or p.suffix.lower() not in _IMAGE_EXTS:
                    continue
                rel = p.relative_to(pic_dir)
                grp = _classify_media_group(rel.parts, p.name)
                all_items.append({
                    "rel_path": rel.as_posix(),
                    "name": p.name,
                    "group": grp,
                    "subfolder": rel.parts[0] if len(rel.parts) > 1 else "",
                })
            matched_media = [m for m in all_items if m["group"] == media_group]
            media_items = (matched_media or all_items)[:60]

    out = {
        "code": proj["code"],
        "step_id": step_id,
        "workbook": wb_name,
        "tables": tables,
        "files": files,
        "media_group": media_group,
        "media_items": media_items,
    }
    if intake_payload is not None:
        out["intake"] = intake_payload
    if aplus_payload is not None:
        out["aplus"] = aplus_payload
    return out
