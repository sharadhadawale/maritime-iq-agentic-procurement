-- P2 supplier evaluation. Runs once per client database. Safe to run again.
IF COL_LENGTH('procurement.rfq', 'delivery_terms') IS NULL
ALTER TABLE procurement.rfq ADD delivery_terms CHAR(3) NULL;
GO
IF OBJECT_ID('procurement.rfq_requirement') IS NULL
CREATE TABLE procurement.rfq_requirement (
    rfq_id         VARCHAR(20)   NOT NULL CONSTRAINT fk_requirement_rfq REFERENCES procurement.rfq,
    requirement_no INT           NOT NULL,
    kind           VARCHAR(12)   NOT NULL
        CONSTRAINT ck_requirement_kind CHECK (kind IN ('TECHNICAL', 'CERTIFICATE')),
    name           NVARCHAR(100) NOT NULL,
    operator       VARCHAR(6)    NULL
        CONSTRAINT ck_requirement_operator CHECK (operator IN ('MIN', 'MAX', 'EQUALS')),
    value          NVARCHAR(100) NULL,
    unit           NVARCHAR(20)  NULL,
    mandatory      BIT           NOT NULL,
    CONSTRAINT pk_rfq_requirement PRIMARY KEY (rfq_id, requirement_no),
    CONSTRAINT ck_requirement_value CHECK
        (kind = 'CERTIFICATE' OR (operator IS NOT NULL AND value IS NOT NULL))
);
GO
-- What happened on finished deliveries. Observed facts only, never promises.
IF OBJECT_ID('procurement.delivery_record') IS NULL
CREATE TABLE procurement.delivery_record (
    transaction_id    VARCHAR(20) NOT NULL CONSTRAINT pk_delivery_record PRIMARY KEY
        CONSTRAINT fk_delivery_transaction REFERENCES procurement.purchase_transaction,
    promised_on       DATE        NOT NULL,
    delivered_on      DATE        NOT NULL,
    accepted_quantity INT         NOT NULL
        CONSTRAINT ck_delivery_accepted CHECK (accepted_quantity >= 0)
);
GO
-- A saved result is evidence for a decision, so the application cannot change it.
IF OBJECT_ID('procurement.supplier_evaluation') IS NULL
CREATE TABLE procurement.supplier_evaluation (
    evaluation_id  INT IDENTITY(1,1) NOT NULL CONSTRAINT pk_supplier_evaluation PRIMARY KEY,
    rfq_id         VARCHAR(20)   NOT NULL CONSTRAINT fk_evaluation_rfq REFERENCES procurement.rfq,
    policy_version VARCHAR(20)   NOT NULL,
    result         NVARCHAR(MAX) NOT NULL CONSTRAINT ck_evaluation_json CHECK (ISJSON(result) = 1),
    created_by     VARCHAR(100)  NOT NULL,
    created_at     DATETIME2(3)  NOT NULL CONSTRAINT df_evaluation_created DEFAULT SYSUTCDATETIME()
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_evaluation_rfq')
CREATE INDEX ix_evaluation_rfq ON procurement.supplier_evaluation (rfq_id, evaluation_id DESC);
GO
