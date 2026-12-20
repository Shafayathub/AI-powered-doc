-- CreateEnum
CREATE TYPE "ExtractionMethod" AS ENUM ('LLM', 'RULES', 'TABLE');

-- CreateTable
CREATE TABLE "invoices" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "document_id" UUID NOT NULL,
    "sequence" INTEGER NOT NULL,
    "page_start" INTEGER,
    "page_end" INTEGER,
    "sheet_name" TEXT,
    "source_rows" INTEGER[] DEFAULT ARRAY[]::INTEGER[],
    "method" "ExtractionMethod" NOT NULL,
    "model" TEXT,
    "invoice_number" TEXT,
    "invoice_date" DATE,
    "due_date" DATE,
    "supplier_name" TEXT,
    "supplier_address" TEXT,
    "supplier_tax_id" TEXT,
    "customer_name" TEXT,
    "customer_address" TEXT,
    "po_number" TEXT,
    "currency" CHAR(3),
    "subtotal" DECIMAL(18,4),
    "tax_amount" DECIMAL(18,4),
    "total_amount" DECIMAL(18,4),
    "line_items" JSONB NOT NULL DEFAULT '[]',
    "field_status" JSONB NOT NULL DEFAULT '{}',
    "warnings" TEXT[] DEFAULT ARRAY[]::TEXT[],
    "created_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "invoices_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "llm_responses" (
    "cache_key" TEXT NOT NULL,
    "provider" TEXT NOT NULL,
    "model" TEXT NOT NULL,
    "response" JSONB NOT NULL,
    "prompt_tokens" INTEGER,
    "completion_tokens" INTEGER,
    "latency_ms" INTEGER,
    "created_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "llm_responses_pkey" PRIMARY KEY ("cache_key")
);

-- CreateIndex
CREATE INDEX "invoices_invoice_number_idx" ON "invoices"("invoice_number");

-- CreateIndex
CREATE INDEX "invoices_supplier_name_idx" ON "invoices"("supplier_name");

-- CreateIndex
CREATE UNIQUE INDEX "invoices_document_id_sequence_key" ON "invoices"("document_id", "sequence");

-- AddForeignKey
ALTER TABLE "invoices" ADD CONSTRAINT "invoices_document_id_fkey" FOREIGN KEY ("document_id") REFERENCES "documents"("id") ON DELETE CASCADE ON UPDATE CASCADE;
