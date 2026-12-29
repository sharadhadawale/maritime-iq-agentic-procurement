-- P1 core ERP. Runs once per client database. Safe to run again.
IF SCHEMA_ID('accounting') IS NULL EXEC('CREATE SCHEMA accounting');
GO
-- source_version is the contact card version this row was last built from, and
-- profile_version is the JCDS profile version.
IF COL_LENGTH('procurement.supplier_master', 'source_version') IS NULL
ALTER TABLE procurement.supplier_master ADD
    source_version  INT          NOT NULL CONSTRAINT df_supplier_source_version DEFAULT 0,
    profile_version INT          NOT NULL CONSTRAINT df_supplier_profile_version DEFAULT 0,
    category       NVARCHAR(100) NULL,
    contact_name   NVARCHAR(200) NULL,
    contact_email  NVARCHAR(200) NULL,
    updated_at     DATETIME2(3)  NULL;
GO
IF COL_LENGTH('procurement.supplier_vessel', 'active') IS NULL
ALTER TABLE procurement.supplier_vessel ADD
    active BIT NOT NULL CONSTRAINT df_supplier_vessel_active DEFAULT 1;
GO
IF OBJECT_ID('procurement.rfq_number') IS NULL
    CREATE SEQUENCE procurement.rfq_number AS INT START WITH 1;
GO
IF OBJECT_ID('procurement.po_number') IS NULL
    CREATE SEQUENCE procurement.po_number AS INT START WITH 1;
GO
-- With a cache, a restart of SQL Server would skip up to 50 numbers.
ALTER SEQUENCE procurement.rfq_number NO CACHE;
ALTER SEQUENCE procurement.po_number NO CACHE;
GO
-- budget is internal. It is never copied to the Supplier Portal.
IF OBJECT_ID('procurement.rfq') IS NULL
CREATE TABLE procurement.rfq (
    rfq_id      VARCHAR(20)   NOT NULL CONSTRAINT pk_rfq PRIMARY KEY,
    title       NVARCHAR(200) NOT NULL,
    vessel_id   VARCHAR(20)   NOT NULL CONSTRAINT fk_rfq_vessel REFERENCES procurement.vessel,
    currency    CHAR(3)       NOT NULL,
    quote_due   DATE          NOT NULL,
    required_by DATE          NOT NULL,
    budget      DECIMAL(18,2) NULL CONSTRAINT ck_rfq_budget CHECK (budget >= 0),
    status      VARCHAR(20)   NOT NULL CONSTRAINT ck_rfq_status CHECK (status IN ('OPEN', 'AWARDED')),
    version     INT           NOT NULL,
    created_by  VARCHAR(100)  NOT NULL,
    created_at  DATETIME2(3)  NOT NULL CONSTRAINT df_rfq_created DEFAULT SYSUTCDATETIME(),
    CONSTRAINT uq_rfq_vessel UNIQUE (rfq_id, vessel_id)
);
GO
IF OBJECT_ID('procurement.rfq_line') IS NULL
CREATE TABLE procurement.rfq_line (
    rfq_id   VARCHAR(20)   NOT NULL CONSTRAINT fk_rfq_line_rfq REFERENCES procurement.rfq,
    line_no  INT           NOT NULL,
    item     NVARCHAR(200) NOT NULL,
    quantity DECIMAL(12,3) NOT NULL CONSTRAINT ck_rfq_line_quantity CHECK (quantity > 0),
    unit     VARCHAR(10)   NOT NULL,
    CONSTRAINT pk_rfq_line PRIMARY KEY (rfq_id, line_no)
);
GO
-- The two composite keys together mean: this supplier serves this RFQ's vessel.
IF OBJECT_ID('procurement.rfq_invitation') IS NULL
CREATE TABLE procurement.rfq_invitation (
    rfq_id       VARCHAR(20) NOT NULL,
    supplier_key INT         NOT NULL,
    vessel_id    VARCHAR(20) NOT NULL,
    CONSTRAINT pk_rfq_invitation PRIMARY KEY (rfq_id, supplier_key),
    CONSTRAINT fk_invitation_rfq FOREIGN KEY (rfq_id, vessel_id)
        REFERENCES procurement.rfq (rfq_id, vessel_id),
    CONSTRAINT fk_invitation_supplier_vessel FOREIGN KEY (supplier_key, vessel_id)
        REFERENCES procurement.supplier_vessel (supplier_key, vessel_id)
);
GO
IF OBJECT_ID('procurement.quotation') IS NULL
CREATE TABLE procurement.quotation (
    quotation_id    VARCHAR(60)   NOT NULL CONSTRAINT pk_quotation PRIMARY KEY,
    rfq_id          VARCHAR(20)   NOT NULL,
    supplier_key    INT           NOT NULL,
    revision        INT           NOT NULL,
    currency        CHAR(3)       NOT NULL,
    total           DECIMAL(18,2) NOT NULL CONSTRAINT ck_quotation_total CHECK (total > 0),
    lead_days       INT           NOT NULL CONSTRAINT ck_quotation_lead CHECK (lead_days >= 0),
    warranty_months INT           NOT NULL CONSTRAINT ck_quotation_warranty CHECK (warranty_months >= 0),
    valid_until     DATE          NOT NULL,
    submitted_at    DATETIME2(3)  NOT NULL,
    CONSTRAINT uq_quotation_supplier UNIQUE (rfq_id, supplier_key),
    CONSTRAINT uq_quotation_identity UNIQUE (quotation_id, rfq_id, supplier_key),
    CONSTRAINT fk_quotation_invitation FOREIGN KEY (rfq_id, supplier_key)
        REFERENCES procurement.rfq_invitation (rfq_id, supplier_key)
);
GO
IF OBJECT_ID('procurement.quotation_line') IS NULL
CREATE TABLE procurement.quotation_line (
    quotation_id VARCHAR(60)   NOT NULL CONSTRAINT fk_quotation_line REFERENCES procurement.quotation,
    line_no      INT           NOT NULL,
    unit_price   DECIMAL(18,2) NOT NULL CONSTRAINT ck_quotation_price CHECK (unit_price > 0),
    CONSTRAINT pk_quotation_line PRIMARY KEY (quotation_id, line_no)
);
GO
IF OBJECT_ID('procurement.purchase_order') IS NULL
CREATE TABLE procurement.purchase_order (
    po_id           VARCHAR(20)   NOT NULL CONSTRAINT pk_purchase_order PRIMARY KEY,
    rfq_id          VARCHAR(20)   NOT NULL,
    quotation_id    VARCHAR(60)   NOT NULL,
    supplier_key    INT           NOT NULL,
    vessel_id       VARCHAR(20)   NOT NULL,
    currency        CHAR(3)       NOT NULL,
    total           DECIMAL(18,2) NOT NULL CONSTRAINT ck_po_total CHECK (total > 0),
    status          VARCHAR(20)   NOT NULL CONSTRAINT ck_po_status
        CHECK (status IN ('PENDING_APPROVAL', 'ISSUED', 'REJECTED', 'ACKNOWLEDGED')),
    version         INT           NOT NULL,
    created_by      VARCHAR(100)  NOT NULL,
    created_at      DATETIME2(3)  NOT NULL CONSTRAINT df_po_created DEFAULT SYSUTCDATETIME(),
    decided_by      VARCHAR(100)  NULL,
    decided_at      DATETIME2(3)  NULL,
    acknowledged_by VARCHAR(100)  NULL,
    acknowledged_at DATETIME2(3)  NULL,
    CONSTRAINT ck_po_two_people CHECK (decided_by <> created_by),
    CONSTRAINT ck_po_decided CHECK (status = 'PENDING_APPROVAL' OR decided_by IS NOT NULL),
    CONSTRAINT fk_po_quotation FOREIGN KEY (quotation_id, rfq_id, supplier_key)
        REFERENCES procurement.quotation (quotation_id, rfq_id, supplier_key),
    CONSTRAINT fk_po_supplier_vessel FOREIGN KEY (supplier_key, vessel_id)
        REFERENCES procurement.supplier_vessel (supplier_key, vessel_id)
);
GO
-- One live order per RFQ. A rejected order allows another.
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'uq_po_live_rfq')
CREATE UNIQUE INDEX uq_po_live_rfq ON procurement.purchase_order (rfq_id)
    WHERE status IN ('PENDING_APPROVAL', 'ISSUED', 'ACKNOWLEDGED');
GO
IF OBJECT_ID('procurement.purchase_order_line') IS NULL
CREATE TABLE procurement.purchase_order_line (
    po_id      VARCHAR(20)   NOT NULL CONSTRAINT fk_po_line_po REFERENCES procurement.purchase_order,
    line_no    INT           NOT NULL,
    item       NVARCHAR(200) NOT NULL,
    quantity   DECIMAL(12,3) NOT NULL,
    unit       VARCHAR(10)   NOT NULL,
    unit_price DECIMAL(18,2) NOT NULL,
    line_total DECIMAL(18,2) NOT NULL,
    CONSTRAINT pk_po_line PRIMARY KEY (po_id, line_no)
);
GO
-- Events are written in the same transaction as the change they describe.
IF OBJECT_ID('procurement.outbox') IS NULL
CREATE TABLE procurement.outbox (
    event_id          VARCHAR(36)   NOT NULL CONSTRAINT pk_outbox PRIMARY KEY,
    event_type        VARCHAR(100)  NOT NULL,
    aggregate_id      VARCHAR(100)  NOT NULL,
    aggregate_version INT           NOT NULL,
    correlation_id    VARCHAR(64)   NOT NULL,
    occurred_at       DATETIME2(3)  NOT NULL CONSTRAINT df_outbox_occurred DEFAULT SYSUTCDATETIME(),
    status            VARCHAR(20)   NOT NULL CONSTRAINT df_outbox_status DEFAULT 'PENDING',
    status_at         DATETIME2(3)  NOT NULL CONSTRAINT df_outbox_status_at DEFAULT SYSUTCDATETIME(),
    attempts          INT           NOT NULL CONSTRAINT df_outbox_attempts DEFAULT 0,
    replays           INT           NOT NULL CONSTRAINT df_outbox_replays DEFAULT 0,
    error             NVARCHAR(200) NULL
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_outbox_pending')
CREATE INDEX ix_outbox_pending ON procurement.outbox (occurred_at) WHERE status = 'PENDING';
GO
IF OBJECT_ID('procurement.audit_log') IS NULL
CREATE TABLE procurement.audit_log (
    audit_id       INT IDENTITY(1,1) NOT NULL CONSTRAINT pk_procurement_audit PRIMARY KEY,
    at             DATETIME2(3)  NOT NULL CONSTRAINT df_procurement_audit_at DEFAULT SYSUTCDATETIME(),
    actor          VARCHAR(100)  NOT NULL,
    action         VARCHAR(50)   NOT NULL,
    entity         VARCHAR(100)  NOT NULL,
    correlation_id VARCHAR(64)   NOT NULL
);
GO
IF OBJECT_ID('accounting.bank_master') IS NULL
CREATE TABLE accounting.bank_master (
    bank_code VARCHAR(20)   NOT NULL CONSTRAINT pk_bank_master PRIMARY KEY,
    bank_name NVARCHAR(200) NOT NULL,
    country   NVARCHAR(100) NOT NULL
);
GO
IF OBJECT_ID('accounting.supplier_finance') IS NULL
CREATE TABLE accounting.supplier_finance (
    supplier_key   INT          NOT NULL CONSTRAINT pk_supplier_finance PRIMARY KEY
        CONSTRAINT fk_supplier_finance_supplier REFERENCES procurement.supplier_master,
    source_version INT          NOT NULL,
    updated_at     DATETIME2(3) NOT NULL CONSTRAINT df_supplier_finance_updated DEFAULT SYSUTCDATETIME()
);
GO
IF OBJECT_ID('accounting.bank_account') IS NULL
CREATE TABLE accounting.bank_account (
    account_id        INT IDENTITY(1,1) NOT NULL CONSTRAINT pk_bank_account PRIMARY KEY,
    supplier_key      INT          NOT NULL
        CONSTRAINT fk_bank_account_supplier REFERENCES procurement.supplier_master,
    bank_code         VARCHAR(20)  NOT NULL
        CONSTRAINT fk_bank_account_bank REFERENCES accounting.bank_master,
    account_reference VARCHAR(50)  NOT NULL
        CONSTRAINT ck_bank_account_synthetic CHECK (account_reference LIKE 'FICT-%'),
    currency          CHAR(3)      NOT NULL,
    status            VARCHAR(10)  NOT NULL
        CONSTRAINT ck_bank_account_status CHECK (status IN ('PENDING', 'VERIFIED', 'REJECTED')),
    entered_by        VARCHAR(100) NOT NULL,
    decided_by        VARCHAR(100) NULL,
    decided_at        DATETIME2(3) NULL,
    CONSTRAINT uq_bank_account UNIQUE (supplier_key, bank_code, account_reference, currency),
    CONSTRAINT uq_bank_account_status UNIQUE (account_id, supplier_key, status),
    CONSTRAINT ck_bank_account_two_people CHECK (decided_by <> entered_by),
    CONSTRAINT ck_bank_account_decided CHECK (status = 'PENDING' OR decided_by IS NOT NULL)
);
GO
-- The foreign key includes the status, so only a VERIFIED account can ever be here.
IF OBJECT_ID('accounting.supplier_payment_account') IS NULL
CREATE TABLE accounting.supplier_payment_account (
    supplier_key   INT          NOT NULL CONSTRAINT pk_supplier_payment_account PRIMARY KEY,
    account_id     INT          NOT NULL,
    account_status VARCHAR(10)  NOT NULL CONSTRAINT df_payment_status DEFAULT 'VERIFIED'
        CONSTRAINT ck_payment_verified CHECK (account_status = 'VERIFIED'),
    approved_by    VARCHAR(100) NOT NULL,
    approved_at    DATETIME2(3) NOT NULL CONSTRAINT df_payment_approved DEFAULT SYSUTCDATETIME(),
    CONSTRAINT fk_payment_verified_account FOREIGN KEY (account_id, supplier_key, account_status)
        REFERENCES accounting.bank_account (account_id, supplier_key, status)
);
GO
IF OBJECT_ID('accounting.audit_log') IS NULL
CREATE TABLE accounting.audit_log (
    audit_id       INT IDENTITY(1,1) NOT NULL CONSTRAINT pk_accounting_audit PRIMARY KEY,
    at             DATETIME2(3) NOT NULL CONSTRAINT df_accounting_audit_at DEFAULT SYSUTCDATETIME(),
    actor          VARCHAR(100) NOT NULL,
    action         VARCHAR(50)  NOT NULL,
    entity         VARCHAR(100) NOT NULL,
    correlation_id VARCHAR(64)  NOT NULL
);
GO
