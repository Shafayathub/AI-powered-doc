import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  Clock3,
  Info,
  Loader2,
  XCircle,
  type LucideIcon,
} from 'lucide-react';
import type { ButtonHTMLAttributes, ReactNode } from 'react';
import { STATUS_LABELS, humanize } from '@/lib/format';
import type { DocumentStatus, ValidationIssue } from '@/lib/types';

export function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(' ');
}

export function Card({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <section
      className={cx(
        'rounded-2xl border border-zinc-200/80 bg-white/80 shadow-sm shadow-zinc-200/40 backdrop-blur dark:border-zinc-800 dark:bg-zinc-900/70 dark:shadow-none',
        className,
      )}
    >
      {children}
    </section>
  );
}

const BUTTON_VARIANTS = {
  primary:
    'bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm shadow-indigo-500/30 hover:from-indigo-500 hover:to-violet-500',
  secondary:
    'border border-zinc-200 bg-white text-zinc-800 hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800',
  success: 'bg-emerald-600 text-white hover:bg-emerald-500',
  danger:
    'border border-red-200 bg-white text-red-700 hover:bg-red-50 dark:border-red-900 dark:bg-zinc-900 dark:text-red-300 dark:hover:bg-red-950',
  ghost: 'text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800',
} as const;

export function Button({
  variant = 'secondary',
  busy = false,
  icon: Icon,
  children,
  className,
  disabled,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: keyof typeof BUTTON_VARIANTS;
  busy?: boolean;
  icon?: LucideIcon;
}) {
  return (
    <button
      type="button"
      {...props}
      disabled={disabled || busy}
      className={cx(
        'inline-flex items-center justify-center gap-2 rounded-xl px-3.5 py-2 text-sm font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 disabled:cursor-not-allowed disabled:opacity-60',
        BUTTON_VARIANTS[variant],
        className,
      )}
    >
      {busy ? (
        <Loader2 className="size-4 animate-spin" aria-hidden />
      ) : (
        Icon && <Icon className="size-4" aria-hidden />
      )}
      {children}
    </button>
  );
}

const TONES = {
  neutral:
    'bg-zinc-100 text-zinc-700 ring-zinc-200 dark:bg-zinc-800 dark:text-zinc-300 dark:ring-zinc-700',
  blue: 'bg-sky-50 text-sky-700 ring-sky-200 dark:bg-sky-950 dark:text-sky-300 dark:ring-sky-900',
  indigo:
    'bg-indigo-50 text-indigo-700 ring-indigo-200 dark:bg-indigo-950 dark:text-indigo-300 dark:ring-indigo-900',
  green:
    'bg-emerald-50 text-emerald-700 ring-emerald-200 dark:bg-emerald-950 dark:text-emerald-300 dark:ring-emerald-900',
  amber:
    'bg-amber-50 text-amber-800 ring-amber-200 dark:bg-amber-950 dark:text-amber-300 dark:ring-amber-900',
  red: 'bg-red-50 text-red-700 ring-red-200 dark:bg-red-950 dark:text-red-300 dark:ring-red-900',
} as const;

export type Tone = keyof typeof TONES;

export function Badge({
  tone = 'neutral',
  icon: Icon,
  children,
  className,
}: {
  tone?: Tone;
  icon?: LucideIcon;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cx(
        'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset',
        TONES[tone],
        className,
      )}
    >
      {Icon && <Icon className="size-3.5" aria-hidden />}
      {children}
    </span>
  );
}

const STATUS_STYLE: Record<DocumentStatus, { tone: Tone; icon: LucideIcon; spin?: boolean }> = {
  QUEUED: { tone: 'neutral', icon: Clock3 },
  PROCESSING: { tone: 'blue', icon: Loader2, spin: true },
  COMPLETED: { tone: 'green', icon: CheckCircle2 },
  NEEDS_REVIEW: { tone: 'amber', icon: AlertTriangle },
  FAILED: { tone: 'red', icon: XCircle },
};

export function StatusBadge({ status }: { status: DocumentStatus }) {
  const style = STATUS_STYLE[status];
  const Icon = style.icon;
  return (
    <span
      className={cx(
        'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold whitespace-nowrap ring-1 ring-inset',
        TONES[style.tone],
      )}
    >
      <Icon className={cx('size-3.5', style.spin && 'animate-spin')} aria-hidden />
      {STATUS_LABELS[status]}
    </span>
  );
}

export function ProgressBar({
  value,
  max,
  className,
}: {
  value: number;
  max: number | null;
  className?: string;
}) {
  const percent = max ? Math.min(100, Math.round((value / max) * 100)) : null;
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={max ?? undefined}
      aria-valuenow={max ? value : undefined}
      className={cx(
        'h-1.5 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800',
        className,
      )}
    >
      <div
        className={cx(
          'h-full rounded-full bg-gradient-to-r from-indigo-500 to-violet-500 transition-all duration-500',
          percent === null && 'w-1/3 animate-pulse',
        )}
        style={percent === null ? undefined : { width: `${Math.max(percent, 4)}%` }}
      />
    </div>
  );
}

export function Spinner({ label = 'Loading…' }: { label?: string }) {
  return (
    <div
      className="flex items-center justify-center gap-2 py-10 text-sm text-zinc-500"
      role="status"
    >
      <Loader2 className="size-4 animate-spin" aria-hidden />
      {label}
    </div>
  );
}

export function EmptyState({
  icon: Icon = CircleDashed,
  title,
  children,
}: {
  icon?: LucideIcon;
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-12 text-center">
      <div className="rounded-2xl bg-zinc-100 p-3 text-zinc-400 dark:bg-zinc-800">
        <Icon className="size-6" aria-hidden />
      </div>
      <p className="font-medium text-zinc-800 dark:text-zinc-200">{title}</p>
      {children && <div className="max-w-md text-sm text-zinc-500">{children}</div>}
    </div>
  );
}

export function Alert({
  tone = 'red',
  title,
  children,
}: {
  tone?: 'red' | 'amber' | 'blue' | 'green';
  title?: string;
  children: ReactNode;
}) {
  const Icon =
    tone === 'red'
      ? XCircle
      : tone === 'amber'
        ? AlertTriangle
        : tone === 'green'
          ? CheckCircle2
          : Info;
  return (
    <div
      className={cx('flex gap-3 rounded-xl p-3 text-sm ring-1 ring-inset', TONES[tone])}
      role="alert"
    >
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="min-w-0">
        {title && <p className="font-semibold">{title}</p>}
        <div className="break-words">{children}</div>
      </div>
    </div>
  );
}

export function IssueList({ issues }: { issues: ValidationIssue[] }) {
  if (issues.length === 0) return null;
  const sorted = [...issues].sort((a, b) =>
    a.severity === b.severity ? 0 : a.severity === 'error' ? -1 : 1,
  );
  return (
    <ul className="flex flex-col gap-2">
      {sorted.map((issue, index) => {
        const error = issue.severity === 'error';
        const Icon = error ? XCircle : AlertTriangle;
        return (
          <li
            key={`${issue.code}-${issue.field}-${index}`}
            className={cx(
              'flex gap-2.5 rounded-xl px-3 py-2 text-sm ring-1 ring-inset',
              error ? TONES.red : TONES.amber,
            )}
          >
            <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
            <div className="min-w-0">
              <p className="font-medium">{issue.message}</p>
              <p className="text-xs opacity-75">
                {humanize(issue.code)}
                {issue.field ? ` · ${issue.field}` : ''} · {error ? 'error' : 'warning'}
              </p>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
