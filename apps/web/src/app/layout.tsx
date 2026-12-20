import type { Metadata } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import { Nav } from '@/components/nav';
import './globals.css';

const geistSans = Geist({
  variable: '--font-geist-sans',
  subsets: ['latin'],
});

const geistMono = Geist_Mono({
  variable: '--font-geist-mono',
  subsets: ['latin'],
});

export const metadata: Metadata = {
  title: 'DocIntel · Invoice intelligence',
  description: 'Upload, extract, validate and search invoice data',
  other: { 'color-scheme': 'only light' },
};

export default function RootLayout({ children }: LayoutProps<'/'>) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}>
      <body className="app-backdrop flex min-h-full flex-col">
        <Nav />
        <div className="mx-auto flex w-full max-w-7xl flex-1 flex-col px-4 py-6 sm:px-6 sm:py-8">
          {children}
        </div>
        <footer className="border-t border-zinc-200/70 py-4 text-center text-xs text-zinc-500 dark:border-zinc-800">
          OCR · LLM extraction with grounding · validation · keyword &amp; semantic search
        </footer>
      </body>
    </html>
  );
}
