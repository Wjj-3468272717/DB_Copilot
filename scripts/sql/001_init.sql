-- I1：最小数据地基
-- 这个文件只包含"结构 + 数据"，不包含账号和密码（账号在 scripts/db_init.ps1 里建，
-- 密码从 .env 读，绝不写进 Git）。
-- 可重复执行：表用 IF NOT EXISTS，数据用 ON DUPLICATE KEY UPDATE。

CREATE DATABASE IF NOT EXISTS db_copilot
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

USE db_copilot;

-- 商家。I1 只建这一张表；其余 4 张在 I3 随业务问题一起长出来。
-- 时间统一用 DATETIME，存数据库所在机器的本地时间（容器 TZ=Asia/Shanghai）。
CREATE TABLE IF NOT EXISTS merchants (
  id           INT UNSIGNED NOT NULL AUTO_INCREMENT,
  name         VARCHAR(64)  NOT NULL COMMENT '商家名称',
  city         VARCHAR(32)  NOT NULL COMMENT '所在城市',
  onboarded_at DATETIME     NOT NULL COMMENT '入驻时间（本地时间，无时区信息）',
  PRIMARY KEY (id),
  KEY idx_merchants_city (city)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COMMENT = '商家';

-- 20 行种子：6 个城市，入驻时间跨 2023-03 ~ 2025-02。
-- 显式写 id，是为了 I3 的 products.merchant_id 能稳定引用。
INSERT INTO merchants (id, name, city, onboarded_at) VALUES
  ( 1, '沪上鲜果旗舰店',   '上海', '2023-03-14 10:00:00'),
  ( 2, '京华数码专营店',   '北京', '2023-05-02 09:30:00'),
  ( 3, '鹏城优品生活馆',   '深圳', '2023-06-18 14:20:00'),
  ( 4, '西湖茶语',         '杭州', '2023-07-25 11:05:00'),
  ( 5, '蓉城麻辣食光',     '成都', '2023-08-09 16:40:00'),
  ( 6, '江城家居优选',     '武汉', '2023-09-12 10:15:00'),
  ( 7, '沪上文具铺',       '上海', '2023-11-01 08:50:00'),
  ( 8, '京北母婴生活馆',   '北京', '2024-01-08 13:25:00'),
  ( 9, '深蓝运动装备',     '深圳', '2024-02-20 15:10:00'),
  (10, '钱塘潮服饰',       '杭州', '2024-03-15 09:45:00'),
  (11, '天府鲜生',         '成都', '2024-04-22 17:30:00'),
  (12, '汉街美妆集合',     '武汉', '2024-05-30 11:20:00'),
  (13, '外滩烘焙工坊',     '上海', '2024-07-11 07:55:00'),
  (14, '中关村影音店',     '北京', '2024-08-03 14:05:00'),
  (15, '南山宠物生活',     '深圳', '2024-09-19 10:40:00'),
  (16, '西溪家纺',         '杭州', '2024-10-27 16:15:00'),
  (17, '锦里手作文创',     '成都', '2024-11-14 12:35:00'),
  (18, '光谷数码配件',     '武汉', '2024-12-05 09:05:00'),
  (19, '陆家嘴轻食厨房',   '上海', '2025-01-16 11:50:00'),
  (20, '望京图书专营',     '北京', '2025-02-24 15:35:00')
AS m
ON DUPLICATE KEY UPDATE
  name         = m.name,
  city         = m.city,
  onboarded_at = m.onboarded_at;
