import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { RiArrowLeftLine, RiCheckLine, RiCloseLine, RiMailSendLine, RiPlayLine, RiSendPlane2Line } from '@remixicon/react'
import { AgentThinking } from '@/components/application/agent-thinking/agent-thinking'
import { ComposerLoader } from '@/components/application/composer-loader/composer-loader'
import { Chip } from '@/components/base/badges/chip'
import { Button } from '@/components/base/buttons/button'
import { Divider } from '@/components/base/divider/divider'
import { SkeletonText } from '@/components/base/skeleton/skeleton'
import { Tab, TabList, TabPanel, Tabs } from '@/components/base/tabs/tabs'
import { Textarea } from '@/components/base/textarea/textarea'
import { api, type Appeal as AppealData, type Pending, type Session, type Source } from './api'
import { Trace } from './Trace'
import { ConfidenceChip, daysLeft, formatDate, Panel, PriorityChip, showError, StatusChip } from './ui'

const FIRST_MESSAGE = 'Обработай обращение'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[9rem_1fr] items-start gap-3">
      <dt className="text-body-regular text-text-secondary">{label}</dt>
      <dd className="text-body-regular text-text-primary">{children ?? <span className="text-text-tertiary">—</span>}</dd>
    </div>
  )
}

function Sources({ sources }: { sources: Source[] }) {
  if (!sources.length) return null
  return (
    <div className="flex flex-col gap-2">
      <Divider align="start">Источники</Divider>
      <ul className="flex flex-col gap-2">
        {sources.map((source) => (
          <li key={source.doc_id} className="text-body-regular text-text-primary">
            {source.title}
            <p className="text-caption-1-regular text-text-secondary">{source.source}</p>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Confirmation({ pending, busy, onDecision }: {
  pending: Pending
  busy: boolean
  onDecision: (decision: 'approve' | 'reject') => void
}) {
  const card = pending.card
  return (
    <section className="flex flex-col gap-4 rounded-2xl border border-accent-200 bg-accent-50 p-4" aria-label="Подтверждение отправки">
      <header className="flex items-center gap-2">
        <RiMailSendLine className="size-5 text-accent-600" aria-hidden />
        <h3 className="text-headline-medium text-text-primary">{card.action}</h3>
        <Chip variant="caption" color="yellow" className="ms-auto">ждёт подтверждения</Chip>
      </header>
      <dl className="flex flex-col gap-2">
        <Field label="Обращение">{card.appeal_id}</Field>
        <Field label="Получатель">{card.recipient}</Field>
        <Field label="Категория">{card.category}</Field>
        <Field label="Приоритет"><PriorityChip value={card.priority} /></Field>
        <Field label="Срок ответа">{formatDate(card.due_date)}</Field>
        <Field label="Подтвердить до">{pending.expires.slice(11, 16)}</Field>
      </dl>
      <p className="rounded-xl bg-background-primary-default p-3 text-body-regular whitespace-pre-wrap text-text-primary">
        {card.draft}
      </p>
      <Sources sources={card.sources} />
      <div className="flex flex-wrap gap-2">
        <Button leadingIcon={RiCheckLine} disabled={busy} onClick={() => onDecision('approve')}>
          Подтвердить отправку
        </Button>
        <Button variant="secondary" leadingIcon={RiCloseLine} disabled={busy} onClick={() => onDecision('reject')}>
          Отклонить
        </Button>
      </div>
    </section>
  )
}

export function Appeal({ appealId, onBack }: { appealId: string; onBack: () => void }) {
  const [appeal, setAppeal] = useState<AppealData | null>(null)
  const [session, setSession] = useState<Session | null>(null)
  const [busy, setBusy] = useState(false)
  const [waiting, setWaiting] = useState<string | null>(null)
  const [text, setText] = useState('')

  const load = useCallback(async () => {
    const next = await api.appeal(appealId)
    setAppeal(next)
    setSession(next.session_id ? await api.session(next.session_id) : null)
  }, [appealId])

  useEffect(() => {
    load().catch(showError)
  }, [load])

  // One request to the agent at a time. The page takes the new state from the server after each request.
  async function run(work: (sessionId: string) => Promise<unknown>, message?: string) {
    setBusy(true)
    setWaiting(message ?? null)
    let done = true
    try {
      let sessionId = appeal?.session_id
      if (!sessionId) {
        sessionId = await api.open(appealId)
        setAppeal((current) => current && { ...current, session_id: sessionId! })
      }
      await work(sessionId)
    } catch (error) {
      done = false
      showError(error)
    }
    await load().catch(showError)
    setBusy(false)
    setWaiting(null)
    return done
  }

  const send = (message: string) => run((sessionId) => api.send(sessionId, message), message)

  async function submit() {
    const message = text.trim()
    if (!message || busy) return
    setText('')
    if (!(await send(message))) setText(message)
  }

  if (!appeal) {
    return (
      <>
        <Button variant="secondary" size="small" leadingIcon={RiArrowLeftLine} className="self-start" onClick={onBack}>
          Очередь
        </Button>
        <SkeletonText lines={6} />
      </>
    )
  }

  const card = session?.card
  const pending = session?.pending
  const history = session?.history ?? []
  const status = session?.session_status ?? 'new'

  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="secondary" size="small" leadingIcon={RiArrowLeftLine} onClick={onBack}>
          Очередь
        </Button>
        <h1 className="text-title-1-medium text-text-primary">Обращение {appeal.appeal_id}</h1>
        <StatusChip value={status} />
        <p className="text-body-regular text-text-secondary">
          Поступило {formatDate(appeal.received)} · {appeal.channel} · срок ответа {formatDate(appeal.due_date)}
          {status !== 'done' && ` (${daysLeft(appeal.days_left)})`}
        </p>
      </div>

      <Tabs defaultSelectedKey="work">
        <TabList aria-label="Разделы обращения">
          <Tab id="work">Работа с обращением</Tab>
          <Tab id="trace">Трассировка</Tab>
        </TabList>

        <TabPanel id="work" className="grid items-start gap-5 lg:grid-cols-2">
          <div className="flex flex-col gap-5">
            <Panel title="Текст обращения" aside={<Chip variant="caption" color="soft">персональные данные скрыты</Chip>}>
              <p className="text-body-regular whitespace-pre-wrap text-text-primary">{appeal.text}</p>
            </Panel>

            <Panel title="Карточка обращения">
              <dl className="flex flex-col gap-2.5">
                <Field label="Категория">{session?.category_title}</Field>
                <Field label="Приоритет"><PriorityChip value={card?.priority ?? null} /></Field>
                <Field label="Адресат">{card?.addressee}</Field>
                <Field label="Уверенность"><ConfidenceChip value={card?.confidence ?? null} /></Field>
                <Field label="Обоснование">{card?.reason}</Field>
                <Field label="Адрес для ответа">{appeal.has_return_address ? 'есть' : 'нет'}</Field>
                <Field label="Нужен человек">
                  {card?.needs_human ? (
                    <ul className="flex flex-col gap-1 rounded-xl bg-status-rose-background p-3 text-status-rose-text">
                      {card.needs_human_reasons.map((reason) => <li key={reason}>{reason}</li>)}
                    </ul>
                  ) : (
                    card && 'нет'
                  )}
                </Field>
              </dl>
            </Panel>

            <Panel title="Черновик ответа">
              {card?.draft ? (
                <p className="text-body-regular whitespace-pre-wrap text-text-primary">{card.draft}</p>
              ) : (
                <p className="text-body-regular text-text-secondary">Черновика пока нет. Агент сохранит его после поиска норм.</p>
              )}
              <Sources sources={session?.sources ?? []} />
            </Panel>
          </div>

          <Panel title="Диалог с агентом" className="lg:sticky lg:top-4">
            <div className="flex flex-col gap-3" aria-live="polite">
              {!history.length && !waiting && (
                <div className="flex flex-col items-start gap-3">
                  <p className="text-body-regular text-text-secondary">
                    Агент прочитает обращение, определит категорию и приоритет, найдёт нормы и подготовит черновик ответа.
                    Ответ уйдёт заявителю только после вашего подтверждения.
                  </p>
                  <Button leadingIcon={RiPlayLine} disabled={busy} onClick={() => send(FIRST_MESSAGE)}>
                    Обработать обращение
                  </Button>
                </div>
              )}
              {[...history, ...(waiting ? [{ role: 'user' as const, text: waiting }] : [])].map((message, index) => (
                <p
                  key={index}
                  className={
                    message.role === 'user'
                      ? 'max-w-[85%] self-end rounded-2xl bg-background-secondary-default px-3.5 py-2 text-body-regular whitespace-pre-wrap text-text-primary'
                      : 'max-w-[95%] self-start text-body-regular whitespace-pre-wrap text-text-primary'
                  }
                >
                  {message.text}
                </p>
              ))}
              {busy && <AgentThinking variant="wave" label="Агент работает" />}
            </div>

            {pending && <Confirmation pending={pending} busy={busy} onDecision={(decision) => run((id) => api.confirm(id, pending.action_id, decision))} />}

            <ComposerLoader active={busy} radius={16}>
              <div className="flex items-end gap-2 rounded-2xl border border-border-button-default p-2">
                <Textarea
                  aria-label="Сообщение агенту"
                  placeholder="Напишите агенту, например: «сделай короче»"
                  fieldClassName="bg-transparent ring-0"
                  rows={1}
                  maxRows={6}
                  autoResize
                  maxLength={2000}
                  value={text}
                  onChange={setText}
                  isDisabled={busy}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && !event.shiftKey) {
                      event.preventDefault()
                      submit()
                    }
                  }}
                />
                <Button iconOnly leadingIcon={RiSendPlane2Line} aria-label="Отправить" disabled={busy || !text.trim()} onClick={submit} />
              </div>
            </ComposerLoader>
          </Panel>
        </TabPanel>

        <TabPanel id="trace">
          <Trace sessionId={appeal.session_id} live={busy} />
        </TabPanel>
      </Tabs>
    </>
  )
}
