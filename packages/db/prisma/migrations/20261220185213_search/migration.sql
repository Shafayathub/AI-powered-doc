-- CreateExtension
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- CreateExtension
CREATE EXTENSION IF NOT EXISTS "vector";

-- CreateEnum
CREATE TYPE "ChunkKind" AS ENUM ('PAGE', 'INVOICE');

-- CreateTable
CREATE TABLE "document_chunks" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "document_id" UUID NOT NULL,
    "invoice_id" UUID,
    "kind" "ChunkKind" NOT NULL,
    "page_number" INTEGER,
    "chunk_index" INTEGER NOT NULL,
    "text" TEXT NOT NULL,
    "search" tsvector NOT NULL,
    "embedding" vector(384),
    "created_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "document_chunks_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "document_chunks_document_id_kind_idx" ON "document_chunks"("document_id", "kind");

-- CreateIndex
CREATE INDEX "document_chunks_invoice_id_idx" ON "document_chunks"("invoice_id");

-- CreateIndex
CREATE INDEX "document_chunks_search_idx" ON "document_chunks" USING GIN ("search");

-- CreateIndex
CREATE INDEX "invoices_invoice_number_trgm_idx" ON "invoices" USING GIN ("invoice_number" gin_trgm_ops);

-- CreateIndex
CREATE INDEX "invoices_supplier_name_trgm_idx" ON "invoices" USING GIN ("supplier_name" gin_trgm_ops);

-- CreateIndex
CREATE INDEX "invoices_customer_name_trgm_idx" ON "invoices" USING GIN ("customer_name" gin_trgm_ops);

-- CreateIndex
CREATE INDEX "invoices_invoice_date_idx" ON "invoices"("invoice_date");

-- CreateIndex
CREATE INDEX "invoices_total_amount_idx" ON "invoices"("total_amount");

-- AddForeignKey
ALTER TABLE "document_chunks" ADD CONSTRAINT "document_chunks_document_id_fkey" FOREIGN KEY ("document_id") REFERENCES "documents"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "document_chunks" ADD CONSTRAINT "document_chunks_invoice_id_fkey" FOREIGN KEY ("invoice_id") REFERENCES "invoices"("id") ON DELETE CASCADE ON UPDATE CASCADE;
