import { useEffect, useState } from 'react'
import { RiCoinsLine, RiErrorWarningLine, RiHashtag, RiTimerLine } from '@remixicon/react'
import { StatCards, type Stat } from '@/components/application/dashboard/stat-cards'
import { Accordion, AccordionItem } from '@/components/base/accordion/accordion'
import { Chip, type ChipColor } from '@/components/base/badges/chip'
import { SkeletonText } from '@/components/base/skeleton/skeleton'
import { api, type Trace as TraceData, type TraceRow } from './api'
import { showError } from './ui'

const KIND: Record<string, { label: string; color: ChipColor }> = {
  model: { label: 'модель', color: 'purple' },
  tool: { label: 'инструмент', color: 'cyan' },
  guard: { label: 'защита', color: 'orange' },
  confirm: { label: 'подтверждение', color: 'lime' },
  limit: { label: 'лимит', color: 'rose' },
}

const number = (value: number) => value.toLocaleString('ru-RU')
const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} с`
const cost = (usd: number) => `$${usd.toFixed(6)}`

function pretty(text: string) {
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}

function totals(trace: TraceData): Stat[] {
  const total = trace.total
  return [
    { icon: RiCoinsLine, label: 'Стоимость сессии', value: `$${total.cost_usd.toFixed(4)}`,
      delta: `запросов: ${total.requests}`, deltaColor: 'neutral' },
    { icon: RiHashtag, label: 'Токены: вход → выход', value: number(total.tokens_in + total.tokens_out),
      delta: `${number(total.tokens_in)} → ${number(total.tokens_out)}`, deltaColor: 'neutral' },
    { icon: RiTimerLine, label: 'Вызовы: модель / инструменты', value: `${total.model_calls} / ${total.tool_calls}`,
      delta: seconds(total.duration_ms), deltaColor: 'neutral' },
    { icon: RiErrorWarningLine, label: 'Записи с ошибкой', value: String(total.errors),
      delta: `всего: ${trace.rows.length}`, deltaColor: total.errors ? 'rose' : 'lime' },
  ]
}

function Block({ label, text, error }: { label: string; text: string; error?: boolean }) {
  if (!text) return null
  return (
    <div className="flex flex-col gap-1">
      <p className="text-caption-1-medium text-text-secondary">{label}</p>
      <pre className={`overflow-x-auto rounded-xl p-3 font-mono text-caption-1-regular break-words whitespace-pre-wrap ${
        error ? 'bg-status-rose-background text-status-rose-text' : 'bg-background-secondary-default text-text-primary'}`}>
        {text}
      </pre>
    </div>
  )
}

function summary(row: TraceRow) {
  const parts = [row.ts.slice(11)]
  if (row.tokens_in || row.tokens_out) parts.push(`токены: ${number(row.tokens_in)} → ${number(row.tokens_out)}`)
  if (row.cost_usd) parts.push(cost(row.cost_usd))
  if (row.duration_ms) parts.push(seconds(row.duration_ms))
  return parts.join(' · ')
}

export function Trace({ sessionId, live }: { sessionId: string | null; live: boolean }) {
  const [trace, setTrace] = useState<TraceData | null>(null)

  // Пока агент работает, трассировка растёт: перечитываем её каждые 3 секунды.
  useEffect(() => {
    if (!sessionId) return
    api.trace(sessionId).then(setTrace).catch(showError)
    if (!live) return
    const timer = setInterval(() => api.trace(sessionId).then(setTrace).catch(() => {}), 3000)
    return () => clearInterval(timer)
  }, [sessionId, live])

  if (!sessionId) {
    return <p className="text-body-regular text-text-secondary">Трассировка появится после первого сообщения агенту.</p>
  }
  if (!trace) return <SkeletonText lines={6} />

  return (
    <div className="flex flex-col gap-5">
      <StatCards stats={totals(trace)} />
      <Accordion variant="separated" allowsMultipleExpanded>
        {trace.rows.map((row, index) => {
          const kind = KIND[row.kind] ?? { label: row.kind, color: 'neutral' as const }
          return (
            <AccordionItem
              key={index}
              id={String(index)}
              description={summary(row)}
              title={
                <span className="flex flex-wrap items-center gap-2">
                  <span className="text-text-tertiary tabular-nums">Шаг {row.step}</span>
                  <Chip variant="caption" color={kind.color}>{kind.label}</Chip>
                  <span className="font-mono">{row.name}</span>
                  {row.error && <Chip variant="caption" color="rose">ошибка</Chip>}
                </span>
              }
            >
              <div className="flex flex-col gap-3">
                <Block label="Ошибка" text={row.error} error />
                <Block label="Рассуждение модели" text={row.reasoning} />
                <Block label={row.kind === 'model' ? 'Контекст' : 'Аргументы'} text={pretty(row.input)} />
                <Block label={row.kind === 'model' ? 'Ответ модели' : 'Результат'} text={pretty(row.output)} />
              </div>
            </AccordionItem>
          )
        })}
      </Accordion>
    </div>
  )
}
