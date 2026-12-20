-- AlterTable
ALTER TABLE "documents" ADD COLUMN     "approval_note" TEXT,
ADD COLUMN     "approved_at" TIMESTAMP(3);

-- AlterTable
ALTER TABLE "invoices" ADD COLUMN     "approval_note" TEXT,
ADD COLUMN     "approved_at" TIMESTAMP(3);

-- CreateTable
CREATE TABLE "invoice_corrections" (
    "id" UUID NOT NULL,
    "invoice_id" UUID NOT NULL,
    "field" TEXT NOT NULL,
    "previous_value" JSONB,
    "new_value" JSONB,
    "note" TEXT,
    "created_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "invoice_corrections_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "invoice_corrections_invoice_id_created_at_idx" ON "invoice_corrections"("invoice_id", "created_at");

-- AddForeignKey
ALTER TABLE "invoice_corrections" ADD CONSTRAINT "invoice_corrections_invoice_id_fkey" FOREIGN KEY ("invoice_id") REFERENCES "invoices"("id") ON DELETE CASCADE ON UPDATE CASCADE;
