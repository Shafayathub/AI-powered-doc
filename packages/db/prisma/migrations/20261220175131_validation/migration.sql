-- AlterTable
ALTER TABLE "documents" ADD COLUMN     "extraction_warnings" TEXT[] DEFAULT ARRAY[]::TEXT[],
ADD COLUMN     "issues" JSONB NOT NULL DEFAULT '[]';

-- AlterTable
ALTER TABLE "invoices" ADD COLUMN     "duplicate_key" TEXT,
ADD COLUMN     "issues" JSONB NOT NULL DEFAULT '[]',
ADD COLUMN     "needs_review" BOOLEAN NOT NULL DEFAULT false,
ADD COLUMN     "supplier_key" TEXT;

-- CreateIndex
CREATE INDEX "invoices_duplicate_key_idx" ON "invoices"("duplicate_key");

-- CreateIndex
CREATE INDEX "invoices_supplier_key_idx" ON "invoices"("supplier_key");

-- CreateIndex
CREATE INDEX "invoices_needs_review_idx" ON "invoices"("needs_review");
