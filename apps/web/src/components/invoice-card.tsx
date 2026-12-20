'use client';

import {
  BadgeCheck,
  ChevronDown,
  History,
  PencilLine,
  Plus,
  Save,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react';
import { useState } from 'react';
import { api, useApi } from '@/lib/client';
import {
  AMOUNT_FIELDS,
  DATE_FIELDS,
  FIELD_LABELS,
  formatDate,
  formatDateTime,
  formatMoney,
} from '@/lib/format';
import type { FieldState, Invoice, InvoiceDetails, InvoiceField, LineItem } from '@/lib/types';
import { Alert, Badge, Button, Card, IssueList, Spinner, cx, type Tone } from './ui';

const FIELD_ORDER: InvoiceField[] = [
  'invoiceNumber',
  'invoiceDate',
  'dueDate',
  'currency',
  'supplierName',
  'customerName',
  'supplierAddress',
  'customerAddress',
  'supplierTaxId',
  'poNumber',
  'subtotal',
  'taxAmount',
  'totalAmount',
];

const FIELD_STATUS_STYLE: Record<FieldState['status'], { tone: Tone; label: string }> = {
  extracted: { tone: 'green', label: 'Extracted' },
  corrected: { tone: 'indigo', label: 'Corrected' },
  missing: { tone: 'neutral', label: 'Missing' },
  rejected: { tone: 'red', label: 'Not in document' },
  ambiguous: { tone: 'amber', label: 'Ambiguous' },
};

function display(invoice: Invoice, field: InvoiceField): string {
  const value = invoice[field];
  if (value === null) return '—';
  if (AMOUNT_FIELDS.includes(field)) return formatMoney(value, invoice.currency);
  if (DATE_FIELDS.includes(field)) return formatDate(value);
  return value;
}

function FieldStatusHint({ state }: { state?: FieldState }) {
  if (!state) return null;
  const style = FIELD_STATUS_STYLE[state.status];
  const hint =
    state.status === 'rejected' && state.rejectedValue
      ? `Model said “${state.rejectedValue}”, which is not in the document`
      : state.status === 'ambiguous' && state.candidates?.length
        ? `Could be ${state.candidates.join(' or ')}`
        : state.source
          ? `Source: ${state.source}`
          : undefined;
  return (
    <span title={hint} className="inline-flex">
      <Badge tone={style.tone} className="!px-1.5 !py-0 text-[10px]">
        {style.label}
      </Badge>
    </span>
  );
}

function CorrectionHistory({ invoiceId }: { invoiceId: string }) {
  const { data, loading, error } = useApi<InvoiceDetails>(`/invoices/${invoiceId}`);
  if (loading) return <Spinner label="Loading history…" />;
  if (error) return <p className="text-sm text-red-600">{error}</p>;
  if (!data || data.corrections.length === 0) {
    return <p className="text-sm text-zinc-500">No manual corrections yet.</p>;
  }
  const show = (value: unknown) =>
    value === null || value === undefined
      ? '∅'
      : typeof value === 'string'
        ? value
        : Array.isArray(value)
          ? `${value.length} line items`
          : JSON.stringify(value);
  return (
    <ol className="flex flex-col gap-2">
      {data.corrections.map((correction, index) => (
        <li key={index} className="rounded-xl bg-zinc-50 p-3 text-sm dark:bg-zinc-800/60">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium">
              {FIELD_LABELS[correction.field as InvoiceField] ?? 'Line items'}
            </span>
            <span className="text-xs text-zinc-500">{formatDateTime(correction.createdAt)}</span>
          </div>
          <p className="mt-1 break-words">
            <span className="text-red-600 line-through decoration-red-300 dark:text-red-400">
              {show(correction.previousValue)}
            </span>{' '}
            →{' '}
            <span className="font-medium text-emerald-700 dark:text-emerald-400">
              {show(correction.newValue)}
            </span>
          </p>
          {correction.note && <p className="mt-1 text-xs text-zinc-500">“{correction.note}”</p>}
        </li>
      ))}
    </ol>
  );
}

const inputClass =
  'w-full rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 text-sm shadow-sm outline-none transition focus:border-indigo-400 focus:ring-2 focus:ring-indigo-200 dark:border-zinc-700 dark:bg-zinc-950 dark:focus:ring-indigo-900';

function EditForm({
  invoice,
  onCancel,
  onSaved,
}: {
  invoice: Invoice;
  onCancel: () => void;
  onSaved: (message: string) => void;
}) {
  const [values, setValues] = useState<Record<InvoiceField, string>>(
    () =>
      Object.fromEntries(FIELD_ORDER.map((field) => [field, invoice[field] ?? ''])) as Record<
        InvoiceField,
        string
      >,
  );
  const [items, setItems] = useState<LineItem[]>(() =>
    invoice.lineItems.map((item) => ({ ...item })),
  );
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const changedValues = Object.fromEntries(
    FIELD_ORDER.filter((field) => (values[field].trim() || null) !== invoice[field]).map(
      (field) => [field, values[field].trim() || null],
    ),
  );
  const normalizedItems = items.map((item) => ({
    description: item.description?.trim() || null,
    quantity: item.quantity?.trim() || null,
    unitPrice: item.unitPrice?.trim() || null,
    amount: item.amount?.trim() || null,
  }));
  const itemsChanged = JSON.stringify(normalizedItems) !== JSON.stringify(invoice.lineItems);
  const dirty = Object.keys(changedValues).length > 0 || itemsChanged;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const body: Record<string, unknown> = {};
      if (Object.keys(changedValues).length > 0) body.values = changedValues;
      if (itemsChanged) body.lineItems = normalizedItems;
      if (note.trim()) body.note = note.trim();
      const result = await api<{ changed: unknown[]; validationQueued: boolean }>(
        `/invoices/${invoice.id}`,
        {
          method: 'PATCH',
          body: JSON.stringify(body),
        },
      );
      onSaved(
        result.changed.length === 0
          ? 'Nothing changed.'
          : result.validationQueued
            ? `Saved ${result.changed.length} change(s). Re-validating…`
            : 'Saved, but validation could not be queued. Use “Re-validate”.',
      );
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not save');
    } finally {
      setBusy(false);
    }
  }

  const setItem = (index: number, key: keyof LineItem, value: string) =>
    setItems((current) =>
      current.map((item, position) => (position === index ? { ...item, [key]: value } : item)),
    );

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {FIELD_ORDER.map((field) => (
          <label
            key={field}
            className="flex flex-col gap-1 text-xs font-medium text-zinc-600 dark:text-zinc-400"
          >
            <span className="flex items-center justify-between gap-2">
              {FIELD_LABELS[field]}
              {field in changedValues && (
                <Badge tone="indigo" className="!py-0 text-[10px]">
                  edited
                </Badge>
              )}
            </span>
            <input
              className={inputClass}
              type={DATE_FIELDS.includes(field) ? 'date' : 'text'}
              inputMode={AMOUNT_FIELDS.includes(field) ? 'decimal' : undefined}
              placeholder={
                AMOUNT_FIELDS.includes(field) ? '0.00' : field === 'currency' ? 'EUR' : ''
              }
              maxLength={field === 'currency' ? 3 : 500}
              value={values[field]}
              onChange={(event) =>
                setValues((current) => ({ ...current, [field]: event.target.value }))
              }
            />
          </label>
        ))}
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <h4 className="text-sm font-semibold">Line items</h4>
          <Button
            variant="ghost"
            icon={Plus}
            onClick={() =>
              setItems((current) => [
                ...current,
                { description: '', quantity: '', unitPrice: '', amount: '' },
              ])
            }
          >
            Add line
          </Button>
        </div>
        {items.length === 0 && <p className="text-sm text-zinc-500">No line items.</p>}
        {items.map((item, index) => (
          <div
            key={index}
            className="grid grid-cols-[1fr_auto] gap-2 rounded-xl bg-zinc-50 p-2 sm:grid-cols-[3fr_1fr_1fr_1fr_auto] dark:bg-zinc-800/50"
          >
            <input
              aria-label="Description"
              className={cx(inputClass, 'col-span-1')}
              placeholder="Description"
              value={item.description ?? ''}
              onChange={(event) => setItem(index, 'description', event.target.value)}
            />
            <button
              type="button"
              aria-label="Remove line"
              className="row-start-1 grid place-items-center rounded-lg px-2 text-zinc-400 hover:bg-red-50 hover:text-red-600 sm:col-start-5 dark:hover:bg-red-950"
              onClick={() =>
                setItems((current) => current.filter((_, position) => position !== index))
              }
            >
              <Trash2 className="size-4" aria-hidden />
            </button>
            <div className="col-span-2 grid grid-cols-3 gap-2 sm:col-span-3 sm:col-start-2 sm:row-start-1">
              {(['quantity', 'unitPrice', 'amount'] as const).map((key) => (
                <input
                  key={key}
                  aria-label={key}
                  className={inputClass}
                  inputMode="decimal"
                  placeholder={
                    key === 'unitPrice' ? 'Unit price' : key === 'quantity' ? 'Qty' : 'Amount'
                  }
                  value={item[key] ?? ''}
                  onChange={(event) => setItem(index, key, event.target.value)}
                />
              ))}
            </div>
          </div>
        ))}
      </div>

      <label className="flex flex-col gap-1 text-xs font-medium text-zinc-600 dark:text-zinc-400">
        Note (optional, kept in the correction history)
        <input
          className={inputClass}
          value={note}
          maxLength={1000}
          onChange={(event) => setNote(event.target.value)}
        />
      </label>

      {error && <Alert title="Could not save">{error}</Alert>}

      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="ghost" icon={X} onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
        <Button variant="primary" icon={Save} busy={busy} disabled={!dirty} onClick={save}>
          Save corrections
        </Button>
      </div>
    </div>
  );
}

export function InvoiceCard({
  invoice,
  editable,
  onChanged,
}: {
  invoice: Invoice;
  editable: boolean;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [approving, setApproving] = useState(false);
  const [message, setMessage] = useState<{ tone: 'green' | 'red'; text: string } | null>(null);
  const errors = invoice.issues.filter((issue) => issue.severity === 'error').length;
  const location =
    invoice.sheetName !== null
      ? `Sheet “${invoice.sheetName}”`
      : invoice.pageStart !== null
        ? invoice.pageEnd && invoice.pageEnd !== invoice.pageStart
          ? `Pages ${invoice.pageStart}–${invoice.pageEnd}`
          : `Page ${invoice.pageStart}`
        : null;

  async function approve() {
    setApproving(true);
    setMessage(null);
    try {
      await api(`/invoices/${invoice.id}/approve`, { method: 'POST', body: JSON.stringify({}) });
      setMessage({ tone: 'green', text: 'Invoice approved.' });
      onChanged();
    } catch (failure) {
      setMessage({
        tone: 'red',
        text: failure instanceof Error ? failure.message : 'Could not approve',
      });
    } finally {
      setApproving(false);
    }
  }

  return (
    <Card
      className={cx(
        'overflow-hidden',
        invoice.needsReview && 'ring-1 ring-amber-300 dark:ring-amber-800',
      )}
    >
      <div
        className={cx(
          'flex flex-col gap-3 border-b p-4 sm:flex-row sm:items-start sm:justify-between',
          invoice.needsReview
            ? 'border-amber-200 bg-amber-50/60 dark:border-amber-900 dark:bg-amber-950/20'
            : 'border-zinc-100 dark:border-zinc-800',
        )}
      >
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-zinc-500">#{invoice.sequence}</span>
            <h3 className="truncate text-lg font-semibold">
              {invoice.invoiceNumber ?? 'No invoice number'}
            </h3>
            {invoice.needsReview ? (
              <Badge tone="amber">
                Needs review · {errors} {errors === 1 ? 'error' : 'errors'}
              </Badge>
            ) : invoice.approvedAt ? (
              <Badge tone="indigo" icon={ShieldCheck}>
                Approved
              </Badge>
            ) : (
              <Badge tone="green" icon={BadgeCheck}>
                Valid
              </Badge>
            )}
          </div>
          <p className="mt-1 truncate text-sm text-zinc-600 dark:text-zinc-400">
            {invoice.supplierName ?? 'Unknown supplier'} →{' '}
            {invoice.customerName ?? 'Unknown customer'}
          </p>
          <p className="mt-1 text-xs text-zinc-500">
            {[
              location,
              invoice.method === 'LLM'
                ? `LLM · ${invoice.model ?? ''}`
                : invoice.method.toLowerCase().replace('_', ' '),
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
        </div>
        <div className="flex shrink-0 flex-col items-start gap-2 sm:items-end">
          <p className="text-2xl font-bold tabular-nums">
            {formatMoney(invoice.totalAmount, invoice.currency)}
          </p>
          {editable && !editing && (
            <div className="flex flex-wrap gap-2">
              <Button icon={PencilLine} onClick={() => setEditing(true)}>
                Correct
              </Button>
              {invoice.needsReview && (
                <Button variant="success" icon={ShieldCheck} busy={approving} onClick={approve}>
                  Approve
                </Button>
              )}
            </div>
          )}
        </div>
      </div>

      <div className="flex flex-col gap-4 p-4">
        {message && <Alert tone={message.tone}>{message.text}</Alert>}
        {invoice.approvedAt && invoice.issues.length > 0 && (
          <Alert tone="blue" title="Approved by a reviewer despite these issues">
            {formatDateTime(invoice.approvedAt)}
            {invoice.approvalNote ? ` · “${invoice.approvalNote}”` : ''}
          </Alert>
        )}
        <IssueList issues={invoice.issues} />

        {editing ? (
          <EditForm
            invoice={invoice}
            onCancel={() => setEditing(false)}
            onSaved={(text) => {
              setEditing(false);
              setMessage({ tone: 'green', text });
              onChanged();
            }}
          />
        ) : (
          <>
            <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2 xl:grid-cols-3">
              {FIELD_ORDER.map((field) => (
                <div key={field} className="min-w-0">
                  <dt className="flex items-center gap-1.5 text-xs font-medium text-zinc-500">
                    {FIELD_LABELS[field]}
                    <FieldStatusHint state={invoice.fieldStatus[field]} />
                  </dt>
                  <dd
                    className={cx(
                      'mt-0.5 text-sm break-words',
                      invoice[field] === null ? 'text-zinc-400' : 'font-medium',
                      AMOUNT_FIELDS.includes(field) && 'tabular-nums',
                    )}
                  >
                    {display(invoice, field)}
                  </dd>
                </div>
              ))}
            </dl>

            {invoice.lineItems.length > 0 && (
              <div className="overflow-x-auto rounded-xl border border-zinc-100 dark:border-zinc-800">
                <table className="w-full min-w-[32rem] text-sm">
                  <thead className="bg-zinc-50 text-xs text-zinc-500 dark:bg-zinc-800/60">
                    <tr>
                      <th className="px-3 py-2 text-left font-medium">Description</th>
                      <th className="px-3 py-2 text-right font-medium">Qty</th>
                      <th className="px-3 py-2 text-right font-medium">Unit price</th>
                      <th className="px-3 py-2 text-right font-medium">Amount</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                    {invoice.lineItems.map((item, index) => (
                      <tr key={index}>
                        <td className="px-3 py-2">{item.description ?? '—'}</td>
                        <td className="px-3 py-2 text-right tabular-nums">
                          {item.quantity ?? '—'}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums">
                          {formatMoney(item.unitPrice)}
                        </td>
                        <td className="px-3 py-2 text-right font-medium tabular-nums">
                          {formatMoney(item.amount)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}

        {invoice.warnings.length > 0 && (
          <p className="text-xs text-zinc-500">Extraction notes: {invoice.warnings.join(', ')}</p>
        )}

        <div>
          <button
            type="button"
            onClick={() => setHistoryOpen((open) => !open)}
            aria-expanded={historyOpen}
            className="flex items-center gap-1.5 text-sm font-medium text-indigo-600 hover:text-indigo-500 dark:text-indigo-400"
          >
            <History className="size-4" aria-hidden />
            Correction history
            <ChevronDown
              className={cx('size-4 transition', historyOpen && 'rotate-180')}
              aria-hidden
            />
          </button>
          {historyOpen && (
            <div className="mt-3">
              <CorrectionHistory key={invoice.approvedAt ?? invoice.id} invoiceId={invoice.id} />
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}
