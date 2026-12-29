-- Runs once per client database. Safe to run again. "GO" separates batches.
IF SCHEMA_ID('procurement') IS NULL EXEC('CREATE SCHEMA procurement');
GO
IF OBJECT_ID('procurement.vessel') IS NULL
CREATE TABLE procurement.vessel (
    vessel_id   VARCHAR(20)   NOT NULL CONSTRAINT pk_vessel PRIMARY KEY,
    vessel_name NVARCHAR(100) NOT NULL
);
GO
-- supplier_key is local to this client; jcds_supplier_id is the shared identity.
IF OBJECT_ID('procurement.supplier_master') IS NULL
CREATE TABLE procurement.supplier_master (
    supplier_key     INT IDENTITY(1,1) NOT NULL CONSTRAINT pk_supplier_master PRIMARY KEY,
    jcds_supplier_id VARCHAR(20)       NOT NULL CONSTRAINT uq_supplier_master_jcds UNIQUE,
    legal_name       NVARCHAR(200)     NOT NULL
);
GO
IF OBJECT_ID('procurement.supplier_vessel') IS NULL
CREATE TABLE procurement.supplier_vessel (
    supplier_key INT         NOT NULL
        CONSTRAINT fk_supplier_vessel_supplier REFERENCES procurement.supplier_master,
    vessel_id    VARCHAR(20) NOT NULL
        CONSTRAINT fk_supplier_vessel_vessel REFERENCES procurement.vessel,
    CONSTRAINT pk_supplier_vessel PRIMARY KEY (supplier_key, vessel_id)
);
GO
-- The composite key stops a purchase for a vessel the supplier is not assigned to.
IF OBJECT_ID('procurement.purchase_transaction') IS NULL
CREATE TABLE procurement.purchase_transaction (
    transaction_id VARCHAR(20)   NOT NULL CONSTRAINT pk_purchase_transaction PRIMARY KEY,
    supplier_key   INT           NOT NULL,
    vessel_id      VARCHAR(20)   NOT NULL,
    order_date     DATE          NOT NULL,
    item           NVARCHAR(200) NOT NULL,
    quantity       INT           NOT NULL CONSTRAINT ck_purchase_quantity CHECK (quantity > 0),
    unit_price     DECIMAL(18,2) NOT NULL CONSTRAINT ck_purchase_price CHECK (unit_price >= 0),
    currency       CHAR(3)       NOT NULL,
    CONSTRAINT fk_purchase_supplier_vessel FOREIGN KEY (supplier_key, vessel_id)
        REFERENCES procurement.supplier_vessel (supplier_key, vessel_id)
);
GO
