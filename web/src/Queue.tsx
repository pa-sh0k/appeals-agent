import { useCallback, useEffect, useState } from 'react'
import { RiCheckDoubleLine, RiInboxLine, RiRefreshLine, RiSendPlaneLine, RiUserLine } from '@remixicon/react'
import { StatCards, type Stat } from '@/components/application/dashboard/stat-cards'
import { Chip } from '@/components/base/badges/chip'
import { Button } from '@/components/base/buttons/button'
import { Skeleton } from '@/components/base/skeleton/skeleton'
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from '@/components/base/table/table'
import { api, type QueueRow } from './api'
import { daysLeft, formatDate, PriorityChip, showError, StatusChip } from './ui'

const COLUMNS = ['Обращение', 'Поступило', 'Категория', 'Приоритет', 'Срок ответа', 'Статус', 'Нужен человек', 'Черновик ответа']

function queueStats(rows: QueueRow[]): Stat[] {
  const count = (test: (row: QueueRow) => boolean) => rows.filter(test).length
  const share = (part: number) => `${rows.length ? Math.round((100 * part) / rows.length) : 0}%`
  const ready = count((row) => row.status === 'needs_confirmation')
  const human = count((row) => row.needs_human)
  const sent = count((row) => row.status === 'done')
  return [
    { icon: RiInboxLine, label: 'Всего обращений', value: String(rows.length),
      delta: `новых: ${count((row) => row.status === 'new')}`, deltaColor: 'neutral' },
    { icon: RiSendPlaneLine, label: 'Готово к отправке', value: String(ready), delta: share(ready), deltaColor: 'lime' },
    { icon: RiUserLine, label: 'Нужен человек', value: String(human), delta: share(human), deltaColor: 'rose' },
    { icon: RiCheckDoubleLine, label: 'Отправлено', value: String(sent), delta: share(sent), deltaColor: 'lime' },
  ]
}

export function Queue({ onOpen }: { onOpen: (appealId: string) => void }) {
  const [rows, setRows] = useState<QueueRow[] | null>(null)
  const [loading, setLoading] = useState(true)

  const load = useCallback(() => {
    setLoading(true)
    api.queue().then(setRows).catch(showError).finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  const waiting = loading && !rows

  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-title-1-medium text-text-primary">Очередь обращений</h1>
        <Button variant="secondary" size="small" leadingIcon={RiRefreshLine} onClick={load} disabled={loading}>
          Обновить
        </Button>
      </div>

      {waiting ? <Skeleton className="h-[132px] w-full" /> : <StatCards stats={queueStats(rows ?? [])} />}

      <section className="overflow-hidden rounded-3xl border border-border-button-default" aria-busy={loading}>
        {waiting ? (
          <div className="flex flex-col gap-3 p-4">
            {COLUMNS.map((column) => <Skeleton key={column} className="h-10 w-full" />)}
          </div>
        ) : (
          <Table aria-label="Очередь обращений" onRowAction={(key) => onOpen(String(key))}>
            <TableHeader>
              {COLUMNS.map((column, index) => (
                <TableColumn key={column} id={column} isRowHeader={index === 0}>{column}</TableColumn>
              ))}
            </TableHeader>
            <TableBody
              renderEmptyState={() => (
                <p className="p-8 text-center text-body-regular text-text-secondary">
                  Нет данных. Проверьте токен оператора и нажмите «Обновить».
                </p>
              )}
            >
              {(rows ?? []).map((row) => (
                <TableRow key={row.appeal_id} id={row.appeal_id} className="cursor-pointer hover:bg-background-secondary-default">
                  <TableCell className="whitespace-nowrap">{row.appeal_id}</TableCell>
                  <TableCell className="whitespace-nowrap text-text-secondary">{formatDate(row.received)}</TableCell>
                  <TableCell>{row.category_title ?? <span className="text-text-tertiary">—</span>}</TableCell>
                  <TableCell><PriorityChip value={row.priority} /></TableCell>
                  <TableCell className="whitespace-nowrap">
                    {formatDate(row.due_date)}
                    {row.status !== 'done' && (
                      <p className={row.days_left <= 5 ? 'text-caption-1-medium text-text-error-primary' : 'text-caption-1-regular text-text-secondary'}>
                        {daysLeft(row.days_left)}
                      </p>
                    )}
                  </TableCell>
                  <TableCell><StatusChip value={row.status} /></TableCell>
                  <TableCell className="max-w-64">
                    {row.needs_human ? (
                      <div className="flex flex-col items-start gap-1">
                        <Chip variant="caption" color="rose">нужен человек</Chip>
                        <p className="text-caption-1-regular text-text-secondary">{row.needs_human_reasons.join('; ')}</p>
                      </div>
                    ) : (
                      <span className="text-text-tertiary">—</span>
                    )}
                  </TableCell>
                  <TableCell className="max-w-80">
                    <p className="line-clamp-2 text-body-regular text-text-secondary">{row.draft ?? '—'}</p>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </section>
    </>
  )
}
