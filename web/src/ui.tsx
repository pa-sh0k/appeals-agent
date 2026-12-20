import type { ReactNode } from 'react'
import { Chip, type ChipColor } from '@/components/base/badges/chip'
import { toast } from '@/components/base/toast/toast'
import { cx } from '@/utils/cx'
import { ApiError, type Confidence, type Priority, type SessionStatus } from './api'

const PRIORITY: Record<Priority, { label: string; color: ChipColor }> = {
  high: { label: 'высокий', color: 'rose' },
  normal: { label: 'обычный', color: 'blue' },
  low: { label: 'низкий', color: 'neutral' },
}

const CONFIDENCE: Record<Confidence, { label: string; color: ChipColor }> = {
  high: { label: 'высокая', color: 'lime' },
  medium: { label: 'средняя', color: 'yellow' },
  low: { label: 'низкая', color: 'rose' },
}

const STATUS: Record<SessionStatus, { label: string; color: ChipColor }> = {
  new: { label: 'новое', color: 'neutral' },
  idle: { label: 'в работе', color: 'blue' },
  needs_confirmation: { label: 'готово к отправке', color: 'yellow' },
  needs_human: { label: 'нужен человек', color: 'rose' },
  done: { label: 'отправлено', color: 'lime' },
}

const ERROR_TITLE: Record<number, string> = {
  0: 'Нет связи с сервисом',
  401: 'Нет доступа',
  404: 'Не найдено',
  409: 'Действие не выполнено',
  422: 'Неверный запрос',
  429: 'Слишком много запросов',
  503: 'Модель не отвечает',
}

export function showError(error: unknown) {
  const status = error instanceof ApiError ? error.status : 0
  const title = ERROR_TITLE[status] ?? 'Ошибка сервиса'
  toast.error(status ? `${title} (${status})` : title, {
    description: error instanceof Error ? error.message : String(error),
    duration: 8000,
  })
}

const NONE = <span className="text-text-tertiary">—</span>

export function PriorityChip({ value }: { value: Priority | null }) {
  return value ? <Chip variant="caption" color={PRIORITY[value].color}>{PRIORITY[value].label}</Chip> : NONE
}

export function ConfidenceChip({ value }: { value: Confidence | null }) {
  return value ? <Chip variant="caption" color={CONFIDENCE[value].color}>{CONFIDENCE[value].label}</Chip> : NONE
}

export function StatusChip({ value }: { value: SessionStatus }) {
  return <Chip variant="caption" color={STATUS[value].color}>{STATUS[value].label}</Chip>
}

export function Panel({ title, aside, className, children }: {
  title: string
  aside?: ReactNode
  className?: string
  children: ReactNode
}) {
  return (
    <section className={cx('flex flex-col gap-3 rounded-3xl border border-border-button-default bg-background-primary-default p-5', className)}>
      <header className="flex items-center justify-between gap-3">
        <h2 className="text-headline-medium text-text-primary">{title}</h2>
        {aside}
      </header>
      {children}
    </section>
  )
}

export const formatDate = (iso: string | null) => (iso ? iso.slice(0, 10).split('-').reverse().join('.') : '—')

export function daysLeft(days: number) {
  if (days < 0) return `просрочено на ${-days} дн.`
  return days === 0 ? 'срок сегодня' : `осталось ${days} дн.`
}
