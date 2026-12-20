import { connection } from 'next/server';
import { getApiHealth } from '@/lib/api';

export async function GET() {
  // Health is per request: never prerender or cache it.
  await connection();
  const result = await getApiHealth();
  return Response.json(result, { headers: { 'cache-control': 'no-store' } });
}
