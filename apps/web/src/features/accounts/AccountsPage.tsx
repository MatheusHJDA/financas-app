import { useMutation, useQueryClient, useQuery } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { api } from "../../api/client";
import { useAuth } from "../../auth/AuthProvider";
import {
  Avatar,
  Button,
  Card,
  EmptyState,
  ErrorState,
  IconButton,
  ListItem,
  Money,
  Sheet,
  Skeleton,
  SkeletonGroup,
  useHideValues,
  type Tone,
} from "../../ui";
import { AccountForm } from "./AccountFormFields";
import { ConfirmBar } from "./ConfirmBar";
import { accountToForm, emptyAccountForm, type AccountBody } from "./accountForm";
import { CoupleTotal, InvoicesAndDebts, ownerTotalCents, type Overview } from "./BalancesSection";
import { useAllAccounts } from "./queries";
import {
  ACCOUNT_TYPE_LABEL,
  OWNER_LABEL,
  OWNERS,
  ApiError,
  assertOk,
  canWrite,
  errorMessage,
  type Account,
  type AccountType,
  type Owner,
} from "./shared";
import "./ui.css";
import "./accounts.css";

type Editing = { kind: "new" } | { kind: "edit" | "delete"; account: Account } | null;

const AFTER_CHANGE = ["accounts", "overview", "goals"];
const SHEET_TITLE = {
  new: "Nova conta",
  edit: "Editar conta",
  delete: "Excluir conta",
} as const;
const DELETE_FORBIDDEN = "Você não pode excluir essa conta.";

async function loadOverview(): Promise<Overview> {
  const { data, response } = await api.GET("/overview");
  if (!data) throw new Error(`HTTP ${response.status}`);
  return data;
}

const TONE: Record<AccountType, Tone> = {
  checking: "income",
  savings: "info",
  cash: "warning",
  meal_voucher: "warning",
  credit_card: "expense",
  loan: "expense",
};

/** Contas: saldos por dono (totais vindos da API), faturas abertas, dívidas; criar e editar em painel. */
export default function AccountsPage() {
  const { me } = useAuth();
  const queryClient = useQueryClient();
  const accounts = useAllAccounts();
  const overview = useQuery({ queryKey: ["overview"], queryFn: loadOverview });
  const [editing, setEditing] = useState<Editing>(null);
  const [notice, setNotice] = useState("");

  const save = useMutation({
    mutationFn: async (input: { id: number | null; body: AccountBody }) => {
      if (input.id === null) {
        const { response, error } = await api.POST("/accounts", { body: input.body });
        assertOk(response, error);
      } else {
        const { response, error } = await api.PATCH("/accounts/{id}", {
          params: { path: { id: input.id } },
          body: input.body,
        });
        assertOk(response, error);
      }
    },
    onSuccess: async (_data, input) => {
      setEditing(null);
      setNotice(input.id === null ? "Conta criada." : "Conta atualizada.");
      await refresh();
    },
  });

  const refresh = () => Promise.all(AFTER_CHANGE.map((key) => queryClient.invalidateQueries({ queryKey: [key] })));

  // Exclusão: o servidor só apaga conta sem lançamentos e sem contas fixas (409 nas outras).
  const remove = useMutation({
    mutationFn: async (id: number) => {
      const { response, error } = await api.DELETE("/accounts/{id}", {
        params: { path: { id } },
      });
      assertOk(response, error);
    },
    onSuccess: async () => {
      setEditing(null);
      setNotice("Conta excluída.");
      await refresh();
    },
  });

  // Saída oferecida quando a conta está em uso: inativar (sai dos saldos e das listas de escolha).
  const inactivate = useMutation({
    mutationFn: async (id: number) => {
      const { response, error } = await api.PATCH("/accounts/{id}", {
        params: { path: { id } },
        body: { active: false },
      });
      assertOk(response, error);
    },
    onSuccess: async () => {
      setEditing(null);
      setNotice("Conta inativada.");
      await refresh();
    },
  });

  const open = (next: Editing) => {
    save.reset();
    remove.reset();
    inactivate.reset();
    setNotice("");
    setEditing(next);
  };

  const groups = OWNERS.map((owner) => ({
    owner,
    items: (accounts.data ?? []).filter((a) => a.owner === owner),
  })).filter((g) => g.items.length > 0);

  return (
    <section className="acc-page">
      <header className="acc-head">
        <h1>Contas</h1>
        <Button variant="primary" icon={Plus} onClick={() => open({ kind: "new" })}>
          Nova conta
        </Button>
      </header>
      <p className="u8-sr" role="status" aria-live="polite">
        {notice}
      </p>

      {overview.isLoading ? (
        <SkeletonGroup label="Carregando saldos">
          <Skeleton variant="block" height="76px" />
        </SkeletonGroup>
      ) : null}
      {overview.isError ? (
        <ErrorState message="Não foi possível carregar os saldos." onRetry={() => void overview.refetch()} />
      ) : null}
      {overview.data ? <CoupleTotal overview={overview.data} /> : null}

      <div className="acc-cols">
        <div className="acc-col">
          {accounts.isLoading ? <AccountsSkeleton /> : null}
          {accounts.isError ? (
            <ErrorState message="Não foi possível carregar as contas." onRetry={() => void accounts.refetch()} />
          ) : null}
          {accounts.data && groups.length === 0 ? (
            <EmptyState title="Nenhuma conta ainda" hint="Cadastre a primeira conta para começar a lançar." />
          ) : null}
          {groups.map(({ owner, items }) => (
            <OwnerGroup
              key={owner}
              owner={owner}
              accounts={items}
              totalCents={ownerTotalCents(overview.data, owner)}
              canEdit={(a) => canWrite(me, a.owner)}
              onEdit={(account) => open({ kind: "edit", account })}
            />
          ))}
        </div>
        {overview.data ? (
          <div className="acc-col">
            <InvoicesAndDebts overview={overview.data} />
          </div>
        ) : null}
      </div>

      <Sheet open={editing !== null} title={SHEET_TITLE[editing?.kind ?? "new"]} onClose={() => open(null)}>
        {editing?.kind === "new" ? (
          <AccountForm
            initial={emptyAccountForm(me?.owner ?? "AMBOS")}
            submitLabel="Criar conta"
            busy={save.isPending}
            serverError={save.isError ? errorMessage(save.error, "Você não pode criar conta para esse dono.") : null}
            onSubmit={(body) => save.mutate({ id: null, body })}
            onCancel={() => open(null)}
          />
        ) : null}
        {editing?.kind === "edit" ? (
          <AccountForm
            key={editing.account.id}
            editing
            initial={accountToForm(editing.account)}
            submitLabel="Salvar conta"
            busy={save.isPending}
            serverError={save.isError ? errorMessage(save.error, "Você não pode alterar essa conta.") : null}
            onSubmit={(body) => save.mutate({ id: editing.account.id, body })}
            onCancel={() => open(null)}
          />
        ) : null}
        {editing?.kind === "edit" ? (
          <div className="acc-danger">
            <Button
              variant="danger"
              icon={Trash2}
              block
              aria-label={`Excluir conta ${editing.account.name}`}
              disabled={save.isPending}
              onClick={() => open({ kind: "delete", account: editing.account })}
            >
              Excluir conta
            </Button>
          </div>
        ) : null}
        {editing?.kind === "delete" ? (
          <DeleteAccount
            account={editing.account}
            remove={remove}
            inactivate={inactivate}
            onCancel={() => open({ kind: "edit", account: editing.account })}
          />
        ) : null}
      </Sheet>
    </section>
  );
}

interface DeleteProps {
  account: Account;
  remove: {
    mutate: (id: number) => void;
    isPending: boolean;
    isError: boolean;
    error: unknown;
  };
  inactivate: {
    mutate: (id: number) => void;
    isPending: boolean;
    isError: boolean;
    error: unknown;
  };
  onCancel: () => void;
}

/** Confirmação da exclusão, com o aviso do que ela faz; conta em uso (409) não sai, e o painel oferece inativar. */
function DeleteAccount({ account, remove, inactivate, onCancel }: DeleteProps) {
  const inUse = remove.error instanceof ApiError && remove.error.status === 409;
  const busy = remove.isPending || inactivate.isPending;
  const error = inactivate.isError
    ? errorMessage(inactivate.error, "Você não pode alterar essa conta.")
    : inUse
      ? account.active
        ? "Esta conta está em uso (tem lançamentos ou contas fixas) e não pode ser excluída. Inative-a: ela sai dos saldos e das listas de escolha, e o histórico fica guardado."
        : "Esta conta está em uso (tem lançamentos ou contas fixas) e não pode ser excluída. Ela já está inativa: fora dos saldos e das listas de escolha."
      : remove.isError
        ? errorMessage(remove.error, DELETE_FORBIDDEN)
        : null;
  return (
    <>
      <ConfirmBar
        message={`Excluir a conta ${account.name}?`}
        detail="A conta é apagada para sempre e não dá para desfazer. Só é possível excluir conta sem lançamentos e sem contas fixas; metas ligadas a ela ficam sem conta."
        confirmLabel="Sim, excluir"
        danger
        busy={busy}
        error={error}
        retryable={!remove.isError || !(remove.error instanceof ApiError) || remove.error.status >= 500}
        onConfirm={() => remove.mutate(account.id)}
        onCancel={onCancel}
      />
      {inUse && account.active ? (
        <div className="u8-actions acc-danger">
          <Button
            variant="primary"
            aria-label={`Inativar ${account.name}`}
            disabled={busy}
            onClick={() => inactivate.mutate(account.id)}
          >
            {inactivate.isPending ? "Gravando…" : "Inativar conta"}
          </Button>
        </div>
      ) : null}
    </>
  );
}

interface GroupProps {
  owner: Owner;
  accounts: Account[];
  /**
   * Saldo líquido do dono segundo a API (/overview: só contas ativas líquidas, por isso não bate
   * com a soma da lista); `null` enquanto não chegou (não se soma no front).
   */
  totalCents: number | null;
  canEdit: (a: Account) => boolean;
  onEdit: (a: Account) => void;
}

function OwnerGroup({ owner, accounts, totalCents, canEdit, onEdit }: GroupProps) {
  const label = OWNER_LABEL[owner];
  const { hidden } = useHideValues();
  return (
    <div role="group" aria-label={`Saldos de ${label}`}>
      <Card>
        <div className="acc-group__head">
          <h2 className="acc-group__title">{label}</h2>
          {totalCents !== null ? (
            <p className="acc-group__total" style={{ margin: 0 }}>
              <span>Saldo líquido de {label}</span>
              <Money cents={totalCents} />
            </p>
          ) : null}
        </div>
        <ul className="acc-list">
          {accounts.map((a) => (
            <li key={a.id}>
              <ListItem
                leading={<Avatar name={a.name} tone={a.active ? TONE[a.type] : "neutral"} />}
                title={a.name}
                subtitle={`${ACCOUNT_TYPE_LABEL[a.type]}${a.active ? "" : " · inativa"}`}
                trailing={
                  <span className="acc-trail">
                    <Money cents={a.current_balance_cents} className={a.current_balance_cents < 0 && !hidden ? "acc-neg" : undefined} />
                    {canEdit(a) ? (
                      <IconButton icon={Pencil} label={`Editar conta ${a.name}`} onClick={() => onEdit(a)} />
                    ) : null}
                  </span>
                }
              />
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

/** Esqueleto com a forma dos grupos: cartão com bolha + duas linhas + valor, por conta. */
function AccountsSkeleton() {
  return (
    <SkeletonGroup label="Carregando contas">
      {[0, 1, 2].map((i) => (
        <div key={i} className="acc-skel-row">
          <Skeleton variant="circle" />
          <div className="acc-skel-text">
            <Skeleton width="50%" />
            <Skeleton width="30%" />
          </div>
          <Skeleton width="72px" />
        </div>
      ))}
    </SkeletonGroup>
  );
}
