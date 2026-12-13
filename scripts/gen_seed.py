# -*- coding: utf-8 -*-
"""生成 scripts/sql/002_seed.sql —— I3 的种子数据。

为什么需要这个脚本，而不是手写 SQL：
- 183 条发布尝试、72 个订单、82 条明细手写必然出错：外键指向不存在的商品、
  订单金额和明细之和对不上；
- 固定随机种子 20261213，同样的代码永远产出同样的数据，评测结果才可比。

用法：
    uv run python scripts/gen_seed.py            # 覆盖 scripts/sql/002_seed.sql
    uv run python scripts/gen_seed.py out.sql    # 写到别处

想改数据分布（成功率、失败原因、行数）就改下面的 SUCCESS_P / REASONS_FOR / 循环次数，
重跑生成器，再重新灌库：
    powershell -ExecutionPolicy Bypass -File scripts/db_init.ps1 -SqlFile scripts/sql/002_seed.sql
"""

import os
import random
import sys
from decimal import Decimal

random.seed(20261213)

MERCHANTS = {
    1: ("沪上鲜果旗舰店", "上海"), 2: ("京华数码专营店", "北京"),
    3: ("鹏城优品生活馆", "深圳"), 4: ("西湖茶语", "杭州"),
    5: ("蓉城麻辣食光", "成都"), 6: ("江城家居优选", "武汉"),
    7: ("沪上文具铺", "上海"), 8: ("京北母婴生活馆", "北京"),
    9: ("深蓝运动装备", "深圳"), 10: ("钱塘潮服饰", "杭州"),
    11: ("天府鲜生", "成都"), 12: ("汉街美妆集合", "武汉"),
    13: ("外滩烘焙工坊", "上海"), 14: ("中关村影音店", "北京"),
    15: ("南山宠物生活", "深圳"), 16: ("西溪家纺", "杭州"),
    17: ("锦里手作文创", "成都"), 18: ("光谷数码配件", "武汉"),
    19: ("陆家嘴轻食厨房", "上海"), 20: ("望京图书专营", "北京"),
}

PRODUCTS = [
    (1, 1, "云南蓝莓 500g 冷链直达", "生鲜", "39.90", "on_sale"),
    (2, 1, "赣南脐橙 5 斤装", "生鲜", "29.90", "on_sale"),
    (3, 2, "无线降噪耳机 Pro", "数码", "899.00", "on_sale"),
    (4, 2, "65W 氮化镓充电器", "数码", "129.00", "on_sale"),
    (5, 3, "简约懒人沙发 单人位", "家居", "459.00", "on_sale"),
    (6, 4, "明前龙井 250g", "茶叶", "268.00", "on_sale"),
    (7, 5, "手工火锅底料 6 袋装", "食品", "59.90", "on_sale"),
    (8, 5, "麻辣香锅调料 3 包", "食品", "25.90", "off_shelf"),
    (9, 6, "实木置物架 三层", "家居", "199.00", "on_sale"),
    (10, 7, "按动中性笔 12 支", "文具", "19.90", "on_sale"),
    (11, 8, "婴儿棉柔巾 6 包", "母婴", "49.90", "on_sale"),
    (12, 9, "轻量跑步鞋", "运动", "329.00", "on_sale"),
    (13, 9, "运动速干 T 恤", "运动", "89.00", "on_sale"),
    (14, 10, "真丝短袖衬衫", "服饰", "399.00", "on_sale"),
    (15, 11, "四川爱媛果冻橙 5 斤", "生鲜", "45.90", "on_sale"),
    (16, 12, "氨基酸洁面乳 120g", "美妆", "69.90", "on_sale"),
    (17, 13, "黄油可颂 8 只装", "烘焙", "58.00", "on_sale"),
    (18, 13, "提拉米苏蛋糕 6 寸", "烘焙", "128.00", "draft"),
    (19, 14, "便携蓝牙音箱", "数码", "239.00", "on_sale"),
    (20, 15, "冻干猫粮 1.5kg", "宠物", "158.00", "on_sale"),
    (21, 16, "全棉四件套 1.8m", "家居", "299.00", "on_sale"),
    (22, 17, "蜀绣书签礼盒", "文创", "79.00", "on_sale"),
    (23, 18, "Type-C 数据线 2m", "数码", "29.90", "on_sale"),
    (24, 19, "低脂鸡胸肉沙拉 3 盒", "食品", "49.90", "on_sale"),
    (25, 20, "数据仓库实践 第 2 版", "图书", "89.00", "on_sale"),
]

# 每个商家的发布失败倾向（成功概率），刻意让 5 号商家明显偏高、2 号明显偏低
SUCCESS_P = {1: 0.92, 2: 0.97, 3: 0.60, 4: 0.88, 5: 0.28, 6: 0.85,
             7: 0.90, 8: 0.86, 9: 0.75, 10: 0.83, 11: 0.80, 12: 0.66,
             13: 0.91, 14: 0.87, 15: 0.84, 16: 0.89, 17: 0.82, 18: 0.93,
             19: 0.90, 20: 0.95}
REASONS = ["类目审核不通过", "主图不合规", "标题含违禁词", "价格明显异常", "资质缺失"]
# 每个商家的"病因"不一样，报表才有可解释性；没列的走通用分布
REASONS_FOR = {
    5: ["资质缺失"] * 4 + ["主图不合规", "标题含违禁词"],
    12: ["主图不合规"] * 3 + ["价格明显异常"],
    3: ["价格明显异常"] * 2 + ["类目审核不通过"],
    9: ["标题含违禁词"] * 2 + ["主图不合规"],
}

def d(offset, hour, minute=0):
    """SQL 片段：@day0 - offset 天 + hour 时。@day0 = CURDATE()。"""
    parts = [f"@day0 - INTERVAL {offset} DAY"]
    if hour:
        parts.append(f"+ INTERVAL {hour} HOUR")
    if minute:
        parts.append(f"+ INTERVAL {minute} MINUTE")
    return " ".join(parts)

lines = []
lines.append("-- I3：补齐 products / publish_attempts / orders / order_items 四张表 + 种子数据")
lines.append("-- 由固定种子生成，行数与口径稳定；日期相对 CURDATE() 锚定，所以任何时候跑，「最近 30 天」都有数据。")
lines.append("-- 可重复执行：显式 id + ON DUPLICATE KEY UPDATE。")
lines.append("")
lines.append("USE db_copilot;")
lines.append("SET @day0 = CURDATE();")
lines.append("")

# ---------- products ----------
lines.append("CREATE TABLE IF NOT EXISTS products (")
lines.append("  id          INT UNSIGNED NOT NULL AUTO_INCREMENT,")
lines.append("  merchant_id INT UNSIGNED NOT NULL COMMENT '所属商家',")
lines.append("  title       VARCHAR(128) NOT NULL COMMENT '商品标题',")
lines.append("  category    VARCHAR(32)  NOT NULL COMMENT '类目',")
lines.append("  price       DECIMAL(10,2) NOT NULL COMMENT '售价（元）',")
lines.append("  status      ENUM('on_sale','off_shelf','draft') NOT NULL DEFAULT 'on_sale' COMMENT '在售状态',")
lines.append("  created_at  DATETIME     NOT NULL COMMENT '创建时间（本地时间）',")
lines.append("  PRIMARY KEY (id),")
lines.append("  KEY idx_products_merchant (merchant_id),")
lines.append("  KEY idx_products_category (category),")
lines.append("  CONSTRAINT fk_products_merchant FOREIGN KEY (merchant_id) REFERENCES merchants (id)")
lines.append(") ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '商品';")
lines.append("")
lines.append("INSERT INTO products (id, merchant_id, title, category, price, status, created_at) VALUES")
rows = []
for pid, mid, title, cat, price, status in PRODUCTS:
    off = random.randint(3, 60)
    rows.append(f"  ({pid:2d}, {mid:2d}, '{title}', '{cat}', {price}, '{status}', {d(off, random.randint(9, 20))})")
lines.append(",\n".join(rows) + " AS m")
lines.append("ON DUPLICATE KEY UPDATE")
lines.append("  merchant_id = m.merchant_id, title = m.title, category = m.category,")
lines.append("  price = m.price, status = m.status, created_at = m.created_at;")
lines.append("")

# ---------- publish_attempts ----------
lines.append("CREATE TABLE IF NOT EXISTS publish_attempts (")
lines.append("  id           INT UNSIGNED NOT NULL AUTO_INCREMENT,")
lines.append("  product_id   INT UNSIGNED NOT NULL COMMENT '商品',")
lines.append("  attempted_at DATETIME     NOT NULL COMMENT '发布时间（本地时间）',")
lines.append("  success      TINYINT(1)   NOT NULL COMMENT '1=发布成功 0=失败',")
lines.append("  fail_reason  VARCHAR(64)  NULL COMMENT '失败原因，成功时为 NULL',")
lines.append("  duration_ms  INT UNSIGNED NOT NULL COMMENT '发布耗时（毫秒）',")
lines.append("  PRIMARY KEY (id),")
lines.append("  KEY idx_attempts_time (attempted_at),")
lines.append("  KEY idx_attempts_product (product_id),")
lines.append("  CONSTRAINT fk_attempts_product FOREIGN KEY (product_id) REFERENCES products (id)")
lines.append(") ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '商品发布尝试';")
lines.append("")
lines.append("INSERT INTO publish_attempts (id, product_id, attempted_at, success, fail_reason, duration_ms) VALUES")
rows, aid = [], 0
for pid, mid, *_ in PRODUCTS:
    for _ in range(random.randint(5, 9)):
        aid += 1
        ok = random.random() < SUCCESS_P[mid]
        reason = "NULL" if ok else f"'{random.choice(REASONS_FOR.get(mid, REASONS))}'"
        rows.append(f"  ({aid:3d}, {pid:2d}, {d(random.randint(1, 30), random.randint(8, 22), random.choice([0, 15, 30, 45]))}, "
                    f"{1 if ok else 0}, {reason}, {random.randint(180, 4200)})")
lines.append(",\n".join(rows) + " AS m")
lines.append("ON DUPLICATE KEY UPDATE")
lines.append("  product_id = m.product_id, attempted_at = m.attempted_at, success = m.success,")
lines.append("  fail_reason = m.fail_reason, duration_ms = m.duration_ms;")
lines.append("")

# ---------- orders + order_items ----------
CITIES = ["上海"] * 30 + ["北京"] * 25 + ["深圳"] * 15 + ["杭州"] * 12 + ["成都"] * 8 + ["武汉"] * 6 + ["广州"] * 4
lines.append("CREATE TABLE IF NOT EXISTS orders (")
lines.append("  id          INT UNSIGNED NOT NULL AUTO_INCREMENT,")
lines.append("  merchant_id INT UNSIGNED NOT NULL COMMENT '下单商家',")
lines.append("  ordered_at  DATETIME     NOT NULL COMMENT '下单时间（本地时间）',")
lines.append("  city        VARCHAR(32)  NOT NULL COMMENT '收货城市',")
lines.append("  amount      DECIMAL(12,2) NOT NULL COMMENT '订单金额 = 明细 quantity*unit_price 之和',")
lines.append("  status      ENUM('paid','refunded','pending') NOT NULL DEFAULT 'paid' COMMENT '订单状态，口径只算 paid',")
lines.append("  PRIMARY KEY (id),")
lines.append("  KEY idx_orders_time (ordered_at),")
lines.append("  KEY idx_orders_merchant (merchant_id),")
lines.append("  KEY idx_orders_city (city),")
lines.append("  CONSTRAINT fk_orders_merchant FOREIGN KEY (merchant_id) REFERENCES merchants (id)")
lines.append(") ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '订单';")
lines.append("")
lines.append("CREATE TABLE IF NOT EXISTS order_items (")
lines.append("  id         INT UNSIGNED NOT NULL AUTO_INCREMENT,")
lines.append("  order_id   INT UNSIGNED NOT NULL COMMENT '所属订单',")
lines.append("  product_id INT UNSIGNED NOT NULL COMMENT '商品',")
lines.append("  quantity   INT UNSIGNED NOT NULL COMMENT '数量',")
lines.append("  unit_price DECIMAL(10,2) NOT NULL COMMENT '成交单价（元）',")
lines.append("  PRIMARY KEY (id),")
lines.append("  KEY idx_items_order (order_id),")
lines.append("  KEY idx_items_product (product_id),")
lines.append("  CONSTRAINT fk_items_order FOREIGN KEY (order_id) REFERENCES orders (id),")
lines.append("  CONSTRAINT fk_items_product FOREIGN KEY (product_id) REFERENCES products (id)")
lines.append(") ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '订单明细';")
lines.append("")

price_of = {pid: Decimal(p) for pid, _m, _t, _c, p, _s in PRODUCTS}
mid_of = {pid: mid for pid, mid, _t, _c, _p, _s in PRODUCTS}
prods_by_merchant = {}
for pid, mid, *_ in PRODUCTS:
    prods_by_merchant.setdefault(mid, []).append(pid)

order_rows, item_rows = [], []
oid, iid = 0, 0
for _ in range(72):
    oid += 1
    mid = random.choice(sorted(MERCHANTS))
    off = random.randint(1, 75)
    # 西安只在 30 天以外出现 —— 用来制造「最近 30 天该城市无订单」的空结果
    city = "西安" if off > 30 and random.random() < 0.25 else random.choice(CITIES)
    status = "paid" if random.random() < 0.8 else random.choice(["refunded", "pending"])
    items, total = [], Decimal("0.00")
    for pid in random.sample(prods_by_merchant[mid], k=min(len(prods_by_merchant[mid]), random.randint(1, 2))):
        qty = random.randint(1, 3)
        unit = (price_of[pid] * Decimal(random.choice(["1.00", "0.95", "0.90"]))).quantize(Decimal("0.01"))
        total += unit * qty
        item_rows.append((iid := iid + 1, oid, pid, qty, unit))
    order_rows.append((oid, mid, off, random.randint(6, 23), random.randint(0, 59), city, total, status))

lines.append("INSERT INTO orders (id, merchant_id, ordered_at, city, amount, status) VALUES")
lines.append(",\n".join(
    f"  ({o:2d}, {m:2d}, {d(off, h, mi)}, '{c}', {amt}, '{st}')"
    for o, m, off, h, mi, c, amt, st in order_rows) + " AS m")
lines.append("ON DUPLICATE KEY UPDATE")
lines.append("  merchant_id = m.merchant_id, ordered_at = m.ordered_at, city = m.city,")
lines.append("  amount = m.amount, status = m.status;")
lines.append("")
lines.append("INSERT INTO order_items (id, order_id, product_id, quantity, unit_price) VALUES")
lines.append(",\n".join(f"  ({i:3d}, {o:2d}, {p:2d}, {q}, {u})" for i, o, p, q, u in item_rows) + " AS m")
lines.append("ON DUPLICATE KEY UPDATE")
lines.append("  order_id = m.order_id, product_id = m.product_id,")
lines.append("  quantity = m.quantity, unit_price = m.unit_price;")
lines.append("")

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "sql", "002_seed.sql"
)
out = "\n".join(lines) + "\n"
open(OUT, 'w', encoding='utf-8', newline='\n').write(out)
print('written', OUT)

