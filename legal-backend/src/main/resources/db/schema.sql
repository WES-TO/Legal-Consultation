-- ============================================================================
-- 法律咨询系统 · MySQL 表结构
--
-- 设计取舍：
--   · 用户账号、登录会话、报告全部入库。
--   · reports 表是报告的**单一真相**：正文 + 归属 + 元数据 + 审计摘要合一行。
--     owner 强制非空，按人隔离在数据库层完成；不再靠 audit.jsonl 的 user 字段判定归属。
--   · 法条库（data/norms/*.jsonl）是随代码走的权威原文，保持文件形态。
--   · audit.jsonl 保留为 append-only 运行日志（配额/ETA 仍读它），但不再是归属真相。
-- ============================================================================

CREATE DATABASE IF NOT EXISTS legal_consultation
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE legal_consultation;

-- ----------------------------------------------------------------------------
-- 用户表
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
  username      VARCHAR(64)  NOT NULL COMMENT '用户名，登录与归属都用它',
  password_hash VARCHAR(100) NOT NULL COMMENT 'BCrypt 哈希',
  role          VARCHAR(16)  NOT NULL DEFAULT 'user' COMMENT 'user / admin',
  display_name  VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '界面显示名，空则显示用户名',
  enabled       TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '0=禁用登录',
  created_at    DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at    DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (username),
  CONSTRAINT chk_users_role CHECK (role IN ('user', 'admin'))
) ENGINE=InnoDB COMMENT='登录用户';

-- ----------------------------------------------------------------------------
-- 报告主表（方案 B：正文 + 归属 + 元数据 + 审计摘要合一）
--   ★ owner 强制非空 —— 归属是第一等公民，按人隔离就在这一列上做。
--   ★ markdown 正文入库，报告不再依赖文件系统 out/*.md 才能打开。
--   ★ 旧的无归属报告迁移时统一归给 admin（见 scripts/migrate_reports.py）。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS reports (
  report_name   VARCHAR(64)   NOT NULL COMMENT '报告文件名，如 20261008-120000.md',
  owner         VARCHAR(64)   NOT NULL COMMENT '归属用户名（强制非空），按人隔离据此过滤',
  markdown      LONGTEXT      NOT NULL COMMENT '报告正文',
  ts            VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '生成时间 ISO 字符串',
  query_text    TEXT          NULL COMMENT '咨询问题全文',
  mode          VARCHAR(16)   NULL COMMENT 'civil / criminal / ...',
  model         VARCHAR(64)   NULL COMMENT '实际使用的模型',
  confidence    VARCHAR(32)   NULL,
  charge        VARCHAR(128)  NULL,
  passed        TINYINT(1)    NULL COMMENT '闸门是否通过',
  n_violations  INT           NOT NULL DEFAULT 0,
  elapsed_s     DOUBLE        NULL,
  title         VARCHAR(200)  NOT NULL DEFAULT '',
  note          VARCHAR(2000) NOT NULL DEFAULT '',
  tags          JSON          NULL,
  starred       TINYINT(1)    NOT NULL DEFAULT 0,
  deleted       TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '软删除，可恢复',
  created_at    DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at    DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by    VARCHAR(64)   NOT NULL DEFAULT '',
  PRIMARY KEY (report_name),
  KEY idx_reports_owner (owner),
  KEY idx_reports_deleted (deleted),
  KEY idx_reports_ts (ts),
  CONSTRAINT fk_reports_owner FOREIGN KEY (owner) REFERENCES users(username)
) ENGINE=InnoDB COMMENT='历史报告主表（正文+归属+元数据+审计摘要）';

-- ----------------------------------------------------------------------------
-- 报告元数据覆盖层（兼容旧数据；新部署只读 reports 表即可）
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS report_meta (
  report_name VARCHAR(64)  NOT NULL COMMENT '报告文件名，如 20261008-120000.md',
  owner       VARCHAR(64)  NULL     COMMENT '归属用户名；NULL=旧的无归属记录',
  title       VARCHAR(200) NOT NULL DEFAULT '',
  note        VARCHAR(2000) NOT NULL DEFAULT '',
  tags        JSON         NULL,
  starred     TINYINT(1)   NOT NULL DEFAULT 0,
  deleted     TINYINT(1)   NOT NULL DEFAULT 0,
  updated_ts  DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by  VARCHAR(64)  NOT NULL DEFAULT '',
  PRIMARY KEY (report_name),
  KEY idx_meta_owner (owner),
  KEY idx_meta_deleted (deleted)
) ENGINE=InnoDB COMMENT='历史报告的可编辑元数据（兼容层）';

-- ----------------------------------------------------------------------------
-- 登录会话。token 只存哈希（SHA-256），不存明文。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS auth_sessions (
  token_hash  CHAR(64)     NOT NULL COMMENT 'token 的 SHA-256 十六进制',
  username    VARCHAR(64)  NOT NULL,
  created_at  DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  expires_at  DATETIME(6)  NOT NULL,
  PRIMARY KEY (token_hash),
  KEY idx_session_user (username),
  KEY idx_session_expiry (expires_at),
  CONSTRAINT fk_session_user FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='登录会话';

-- ----------------------------------------------------------------------------
-- 收藏：用户各自收藏分析报告（用户级，不是报告级 —— 复用 reports.starred 会导致
-- 一个人收藏、所有人看到，所以单独建关联表）。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS favorites (
  username    VARCHAR(64)  NOT NULL,
  report_name VARCHAR(64)  NOT NULL,
  created_at  DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (username, report_name),
  KEY idx_fav_report (report_name),
  CONSTRAINT fk_fav_user FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='用户收藏的分析报告';

-- ----------------------------------------------------------------------------
-- 用户反馈：用户提交的信息，管理端可查看/标记处理。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS feedback (
  id          BIGINT       NOT NULL AUTO_INCREMENT,
  username    VARCHAR(64)  NOT NULL COMMENT '提交人',
  content     TEXT         NOT NULL COMMENT '反馈内容',
  status      VARCHAR(16)  NOT NULL DEFAULT 'open' COMMENT 'open / handled',
  reply       VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '管理员回复',
  created_at  DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at  DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY idx_fb_user (username),
  KEY idx_fb_status (status),
  CONSTRAINT fk_fb_user FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='用户反馈';

-- ----------------------------------------------------------------------------
-- 法律智能体对话记录。按用户隔离；每日配额按 role='user' 的当日条数统计。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chat_message (
  id          BIGINT       NOT NULL AUTO_INCREMENT,
  username    VARCHAR(64)  NOT NULL COMMENT '归属用户',
  role        VARCHAR(16)  NOT NULL COMMENT 'user / assistant',
  content     TEXT         NOT NULL COMMENT '消息正文',
  deleted     TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '用户已删除（软删除：用户看不到，管理端仍可见并划线）',
  created_at  DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY idx_chat_user_time (username, created_at),
  CONSTRAINT fk_chat_user FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='法律智能体对话记录';

-- ----------------------------------------------------------------------------
-- 智能体每日配额。★ **独立于 chat_message**：配额是"发生过多少次提问"的事实，
-- 不能因为用户点「清空对话」把消息删了就归零 —— 那样清空一下就能绕过限额。
-- 主键 (username, usage_date) 天然保证"每人每天一行"，不同用户互不影响。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_quota (
  username   VARCHAR(64) NOT NULL COMMENT '用户',
  usage_date DATE        NOT NULL COMMENT '日期',
  used_count INT         NOT NULL DEFAULT 0 COMMENT '当天已用次数',
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (username, usage_date),
  CONSTRAINT fk_quota_user FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='法律智能体每日配额';
