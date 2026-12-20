'use client';

import { FileStack, Search, Sparkles } from 'lucide-react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Suspense } from 'react';
import { HealthPill } from './health-pill';
import { cx } from './ui';

const LINKS = [
  {
    href: '/',
    label: 'Documents',
    icon: FileStack,
    match: (path: string) => path === '/' || path.startsWith('/documents'),
  },
  {
    href: '/search',
    label: 'Search',
    icon: Search,
    match: (path: string) => path.startsWith('/search'),
  },
];

function NavLinks({ pathname }: { pathname: string | null }) {
  return LINKS.map(({ href, label, icon: Icon, match }) => {
    const active = pathname !== null && match(pathname);
    return (
      <Link
        key={href}
        href={href}
        aria-current={active ? 'page' : undefined}
        className={cx(
          'flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition',
          active ? 'bg-white text-zinc-900 shadow-sm' : 'text-zinc-600 hover:text-zinc-900',
        )}
      >
        <Icon className="size-4" aria-hidden />
        {label}
      </Link>
    );
  });
}

/** The current path is request data, so it is read inside Suspense (required by cacheComponents). */
function ActiveNavLinks() {
  return <NavLinks pathname={usePathname()} />;
}

export function Nav() {
  return (
    <header className="sticky top-0 z-30 border-b border-zinc-200/70 bg-white/75 backdrop-blur-xl">
      <div className="mx-auto flex h-16 w-full max-w-7xl items-center justify-between gap-4 px-4 sm:px-6">
        <Link href="/" className="flex items-center gap-2.5 font-semibold tracking-tight">
          <span className="grid size-9 place-items-center rounded-xl bg-gradient-to-br from-indigo-500 via-violet-500 to-fuchsia-500 text-white shadow-md shadow-indigo-500/30">
            <Sparkles className="size-5" aria-hidden />
          </span>
          <span className="hidden sm:inline">
            DocIntel <span className="font-normal text-zinc-500">· Invoice intelligence</span>
          </span>
        </Link>
        <div className="flex items-center gap-3">
          <HealthPill />
          <nav className="flex items-center gap-1 rounded-xl bg-zinc-100/80 p-1" aria-label="Main">
            <Suspense fallback={<NavLinks pathname={null} />}>
              <ActiveNavLinks />
            </Suspense>
          </nav>
        </div>
      </div>
    </header>
  );
}
