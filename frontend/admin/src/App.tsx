import { useEffect, useState, useRef, useCallback, useMemo } from "react";

import {
  bootstrapCsrf,
  login as loginRequest,
  logout as logoutRequest,
  getMe,
  hasSingleActiveMembership,
  getActiveMemberships,
  selectTenant,
  getTenantSettings,
  AuthRequestError,
  type AuthUser,
} from "./auth";

import {
  AccessDeniedError,
  displayDateLabel,
  fetchBookingsForDate,
  formatTenantDate,
  navigateNextDay,
  navigatePreviousDay,
  navigateToday,
  TenantContextRequiredError,
  type BookingItem,
} from "./bookings";
import { BookingDetailView } from "./BookingDetailView";

// Client-side booking status filter values and display labels.
// Uses backend status values internally, not display labels.
export type BookingStatusFilter = "ALL" | "CONFIRMED" | "CHECKED_IN" | "IN_SERVICE" | "COMPLETED" | "NO_SHOW";

const STATUS_FILTER_LABELS: Record<BookingStatusFilter, string> = {
  ALL: "All",
  CONFIRMED: "Confirmed",
  CHECKED_IN: "Checked in",
  IN_SERVICE: "In service",
  COMPLETED: "Completed",
  NO_SHOW: "No-show",
};

type AuthStatus = "loading" | "login" | "error" | "tenant-select" | "authenticated";

interface AppState {
  status: AuthStatus;
  user: AuthUser | null;
  activeTenantName: string | null;
  errorMessage: string | null;
}

function initState(): AppState {
  return { status: "loading", user: null, activeTenantName: null, errorMessage: null };
}

const NAV_ITEMS = [
  { label: "Home", icon: "M3 11.5 12 4l9 7.5M5.5 10v9.5h13V10", available: true },
  { label: "Calendar", icon: "M4 7h16M7 3v4M17 3v4M4 5h16v15H4z", available: false },
  { label: "Bookings", icon: "M5 4h14v16H5zM9 9h6M9 13h6", available: false },
  { label: "Customers", icon: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20a7.5 7.5 0 0 1 15 0", available: false },
  { label: "More", icon: "M5 12h.6M12 12h.6M19 12h.6", available: false },
] as const;

function NavIcon({ path }: { path: string }): JSX.Element {
  return (
    <svg className="nav-icon" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={path} />
    </svg>
  );
}

function initialsOf(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

function statusClass(status: string): string {
  return "status-" + status.toLowerCase().replace(/_/g, "-");
}

function formatAmount(amount: number, currency: string): string {
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(amount);
  } catch {
    return `${amount} ${currency}`;
  }
}

interface AdminTodayShellProps {
  activeTenantName: string | null;
  tenantTimezone: string | null;
  isLoading: boolean;
  onLogout: () => void;
  selectedDate: string;
  dateLabel: string;
  onSelectPrevDay: () => void;
  onSelectNextDay: () => void;
  onSelectToday: () => void;
  bookings: readonly BookingItem[];
  bookingStatus: "idle" | "loading" | "ready" | "error";
  bookingError: string | null;
  onRetryBookings: () => void;
  onViewBooking: (bookingId: number) => void;
  selectedFilter?: BookingStatusFilter;
  onFilterChange?: (filter: BookingStatusFilter) => void;
}

export function AdminTodayShell({
  activeTenantName,
  tenantTimezone,
  isLoading,
  onLogout,
  selectedDate: _selectedDate,
  dateLabel,
  onSelectPrevDay,
  onSelectNextDay,
  onSelectToday,
  bookings,
  bookingStatus,
  bookingError,
  onRetryBookings,
  onViewBooking,
  selectedFilter = "ALL",
  onFilterChange = () => {},
}: AdminTodayShellProps): JSX.Element {
  const formatBookingTime = (value: string): string => {
    try {
      return new Intl.DateTimeFormat(undefined, {
        hour: "numeric",
        minute: "2-digit",
        timeZone: tenantTimezone || "UTC",
      }).format(new Date(value));
    } catch {
      return value;
    }
  };

  const filteredBookings = useMemo(() => {
    if (selectedFilter === "ALL") return bookings;
    return bookings.filter((b) => b.status === selectedFilter);
  }, [bookings, selectedFilter]);

  const summary = useMemo(() => {
    const currencies = new Set(bookings.map((b) => b.payment_summary.currency));
    const currency = currencies.size === 1 ? [...currencies][0] : null;
    const due = bookings.reduce((sum, b) => sum + (Number(b.payment_summary.remaining_amount) || 0), 0);
    return {
      total: bookings.length,
      inProgress: bookings.filter((b) => b.status === "CHECKED_IN" || b.status === "IN_SERVICE").length,
      completed: bookings.filter((b) => b.status === "COMPLETED").length,
      balance: currency ? formatAmount(due, currency) : null,
    };
  }, [bookings]);

  let bookingContent: JSX.Element;
  if (bookingStatus === "loading") {
    bookingContent = <section className="empty-state-panel" aria-live="polite">Loading today&apos;s bookings...</section>;
  } else if (bookingStatus === "error") {
    bookingContent = (
      <section className="empty-state-panel" role="alert">
        <p>{bookingError ?? "Could not load today's bookings."}</p>
        <button type="button" className="btn-primary auth-button" onClick={onRetryBookings}>
          Retry bookings
        </button>
      </section>
    );
  } else if (bookings.length === 0) {
    bookingContent = (
      <section className="empty-state-panel" aria-label="Booking list status">
        <p>No bookings are loaded yet. Connect to the Iris Beauty Studio backend to load today&apos;s appointments.</p>
      </section>
    );
  } else if (filteredBookings.length === 0) {
    bookingContent = (
      <section className="empty-state-panel" aria-label="Booking list status">
        <p>No bookings match this status.</p>
      </section>
    );
  } else {
    bookingContent = (
      <ul className="booking-list" aria-label="Today&apos;s bookings">
        {filteredBookings.map((booking) => (
          <li className={`booking-card ${statusClass(booking.status)}`} key={booking.id}>
            <div className="booking-card-header">
              <strong>{formatBookingTime(booking.start_at)} - {formatBookingTime(booking.end_at)}</strong>
              <span className={`booking-status ${statusClass(booking.status)}`}>{booking.status}</span>
            </div>
            <div className="booking-customer-row">
              <span className="booking-avatar" aria-hidden="true">{initialsOf(booking.customer_display_name)}</span>
              <p className="booking-customer">{booking.customer_display_name}</p>
            </div>
            <p className="booking-detail">
              {booking.services.map((service) => service.service_name_snapshot).join(", ")}
            </p>
            <p className="booking-detail">With {booking.staff_display_name}</p>
            <p className={`booking-payment payment-${booking.payment_summary.payment_status_summary.toLowerCase()}`}>
              Remaining: {booking.payment_summary.remaining_amount} {booking.payment_summary.currency} ({booking.payment_summary.payment_status_summary})
            </p>
            <button type="button" className="booking-details-button" onClick={() => onViewBooking(booking.id)}>
              View details
            </button>
          </li>
        ))}
      </ul>
    );
  }

  return (
    <main className="app-main" role="main">
      <h1 className="page-title">Today</h1>
      <div className="date-nav" role="toolbar" aria-label="Date navigation">
        <button type="button" onClick={onSelectPrevDay} disabled={isLoading} className="btn-secondary date-nav-button" aria-label="Previous day">
          &larr;
        </button>
        <time className="date-nav-date-label">{dateLabel}</time>
        <button type="button" onClick={onSelectNextDay} disabled={isLoading} className="btn-secondary date-nav-button" aria-label="Next day">
          &rarr;
        </button>
        <button type="button" onClick={onSelectToday} disabled={isLoading} className="btn-primary date-today-button" aria-label="Go to today">
          Today
        </button>
      </div>
      <div className="status-filter-row">
        <label htmlFor="booking-status-filter" className="status-filter-label">Status</label>
        <select
          id="booking-status-filter"
          className="status-filter-select"
          value={selectedFilter}
          onChange={(e) => onFilterChange(e.target.value as BookingStatusFilter)}
          aria-label="Filter bookings by status"
        >
          {Object.entries(STATUS_FILTER_LABELS).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </div>
      {bookingStatus === "ready" && summary.total > 0 && (
        <section className="day-summary" aria-label="Day summary">
          <div className="summary-stat"><span className="summary-value">{summary.total}</span><span className="summary-label">Appointments</span></div>
          <div className="summary-stat"><span className="summary-value">{summary.inProgress}</span><span className="summary-label">In progress</span></div>
          <div className="summary-stat"><span className="summary-value">{summary.completed}</span><span className="summary-label">Finished</span></div>
          {summary.balance && (
            <div className="summary-stat"><span className="summary-value">{summary.balance}</span><span className="summary-label">Balance due</span></div>
          )}
        </section>
      )}
      {activeTenantName && (
        <div className="tenant-indicator" aria-label="Active tenant context">
          Tenant: <strong>{activeTenantName}</strong>
        </div>
      )}
      {bookingContent}
      <nav className="app-nav app-nav-desktop" role="navigation" aria-label="Main navigation">
        <ul>
          {NAV_ITEMS.map((item, index) => (
            <li key={item.label}>
              <button
                type="button"
                className="nav-link"
                aria-current={index === 0 ? "page" : undefined}
                aria-disabled={!item.available}
                disabled={!item.available}
                title={item.available ? undefined : `${item.label} coming soon`}
              >
                <NavIcon path={item.icon} />{item.label}
              </button>
            </li>
          ))}
        </ul>
      </nav>
      <nav className="app-nav app-nav-mobile" role="navigation" aria-label="Bottom navigation">
        <ul>
          {NAV_ITEMS.map((item, index) => (
            <li key={item.label}>
              <button
                type="button"
                className="nav-link"
                aria-current={index === 0 ? "page" : undefined}
                aria-disabled={!item.available}
                disabled={!item.available}
                title={item.available ? undefined : `${item.label} coming soon`}
              >
                <NavIcon path={item.icon} />{item.label}
              </button>
            </li>
          ))}
        </ul>
      </nav>
      <div className="auth-controls">
        <button type="button" onClick={onLogout} disabled={isLoading} className="btn-secondary auth-button">
          {isLoading ? "Signing out..." : "Sign out"}
        </button>
      </div>
    </main>
  );
}

function App(): JSX.Element {
  const [state, setState] = useState<AppState>(initState);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [bootstrapAttempt, setBootstrapAttempt] = useState(0);
  const isMountedRef = useRef(true);
  const [bookings, setBookings] = useState<readonly BookingItem[]>([]);
  const [bookingStatus, setBookingStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [bookingError, setBookingError] = useState<string | null>(null);
  const [activeTenantTimezone, setActiveTenantTimezone] = useState<string | null>(null);
  const [selectedBookingId, setSelectedBookingId] = useState<number | null>(null);
  const [selectedDate, setSelectedDate] = useState<string>("");
  const [bookingsReloadToken, setBookingsReloadToken] = useState(0);
  const [selectedFilter, setSelectedFilter] = useState<BookingStatusFilter>("ALL");
  const bookingsRequestRef = useRef(0);
  const bookingsAbortRef = useRef<AbortController | null>(null);

  const loadBookingsForDate = useCallback(async (date: string) => {
    if (!isMountedRef.current || !activeTenantTimezone) return;

    const requestVersion = bookingsRequestRef.current + 1;
    bookingsRequestRef.current = requestVersion;
    bookingsAbortRef.current?.abort();
    const controller = new AbortController();
    bookingsAbortRef.current = controller;
    setBookingStatus("loading");
    try {
      const resp = await fetchBookingsForDate(date, controller.signal);
      if (!isMountedRef.current || controller.signal.aborted || requestVersion !== bookingsRequestRef.current) return;

      setBookings(resp);
      setBookingStatus("ready");
      setBookingError(null);
    } catch (err) {
      if (!isMountedRef.current || controller.signal.aborted || requestVersion !== bookingsRequestRef.current) return;

      if (err instanceof AccessDeniedError) {
        setBookingError("Access denied. Check your session.");
        setBookingStatus("error");
      } else if (err instanceof TenantContextRequiredError) {
        setBookingError("Multiple tenant selection required. Select a tenant context before viewing bookings.");
        setBookingStatus("error");
      } else {
        setBookingError(err instanceof Error ? err.message : "Could not load today's bookings.");
        setBookingStatus("error");
      }
    } finally {
      if (bookingsAbortRef.current === controller) bookingsAbortRef.current = null;
    }
  }, [activeTenantTimezone]);

  const handleSelectPrevDay = useCallback((): void => {
    setBookingStatus("loading");
    setSelectedDate((prev) => navigatePreviousDay(prev, activeTenantTimezone));
  }, [activeTenantTimezone]);

  const handleSelectNextDay = useCallback((): void => {
    setBookingStatus("loading");
    setSelectedDate((prev) => navigateNextDay(prev, activeTenantTimezone));
  }, [activeTenantTimezone]);

  const handleSelectToday = useCallback((): void => {
    const today = navigateToday(activeTenantTimezone);
    setBookingStatus("loading");
    setSelectedDate(today);
    setBookingsReloadToken((token) => token + 1);
  }, [activeTenantTimezone]);

  // ---------------------------------------------------------------- mount: bootstrap → me → route
  useEffect(() => {
    let cancelled = false;
    isMountedRef.current = true;

    async function boot() {
      try {
        await bootstrapCsrf();
        if (cancelled || !isMountedRef.current) return;

        const me = await getMe();
        if (cancelled || !isMountedRef.current) return;

        if (!me) {
          setState({ status: "login", user: null, activeTenantName: null, errorMessage: null });
          return;
        }

        const active = getActiveMemberships(me);

        if (hasSingleActiveMembership(me)) {
          const settings = await getTenantSettings();
          if (cancelled || !isMountedRef.current) return;
          const timezone = settings.timezone ?? "UTC";
          setActiveTenantTimezone(timezone);
          setSelectedDate(formatTenantDate(timezone));
          setState({ status: "authenticated", user: me, activeTenantName: settings.name ?? null, errorMessage: null });
          return;
        }

        if (active.length === 0) {
          setState({ status: "login", user: null, activeTenantName: null, errorMessage: null });
          return;
        }

        setState({ status: "tenant-select", user: me, activeTenantName: null, errorMessage: null });
      } catch (err) {
        if (cancelled || !isMountedRef.current) return;
        const msg = err instanceof Error ? err.message : "Bootstrap failed";

        if (msg === "Unauthenticated") {
          setState({ status: "login", user: null, activeTenantName: null, errorMessage: null });
          return;
        }
        setState({ status: "error", user: null, activeTenantName: null, errorMessage: msg });
      }
    }

    boot();
    return () => {
      cancelled = true;
      isMountedRef.current = false;
    };
  }, [bootstrapAttempt]);

  // ---------------------------------------------------------------- load bookings on authenticated mount / date change
  useEffect(() => {
    if (state.status === "authenticated" && activeTenantTimezone && selectedDate) {
      void loadBookingsForDate(selectedDate);
    }
  }, [state.status, activeTenantTimezone, selectedDate, bookingsReloadToken, loadBookingsForDate]);

  // ---------------------------------------------------------------- login handler
  const handleLogin = useCallback(async (): Promise<void> => {
    if (!email.trim() || !password || isLoading) return;

    setState((s) => ({ ...s, status: "loading", errorMessage: null }));
    setIsLoading(true);

    try {
      const me = await loginRequest(email.trim(), password);
      const active = getActiveMemberships(me);

      if (hasSingleActiveMembership(me)) {
        const settings = await getTenantSettings();
        if (!isMountedRef.current) return;
        const timezone = settings.timezone ?? "UTC";
        setActiveTenantTimezone(timezone);
        setSelectedDate(formatTenantDate(timezone));
        setState({ status: "authenticated", user: me, activeTenantName: settings.name ?? null, errorMessage: null });
        return;
      }

      if (active.length === 0) {
        setState({ status: "error", user: null, activeTenantName: null, errorMessage: "No active tenant membership." });
        return;
      }

      setState({ status: "tenant-select", user: me, activeTenantName: null, errorMessage: null });
    } catch (err) {
      if (!isMountedRef.current) return;
      const msg = err instanceof Error ? err.message : "Login failed";
      const isLoginFailure = err instanceof AuthRequestError &&
        (err.code === "invalid_credentials" || err.code === "login_forbidden");
      setState((s) => ({
        ...s,
        status: isLoginFailure ? "login" : "error",
        errorMessage: msg,
      }));
    } finally {
      if (isMountedRef.current) setIsLoading(false);
    }
  }, [email, password, isLoading]);

  // ---------------------------------------------------------------- tenant selection handler
  const handleTenantSelect = useCallback(
    async (tenantId: string): Promise<void> => {
      if (!state.user || !tenantId || isLoading) return;

      setState((s) => ({ ...s, status: "loading", errorMessage: null }));
      setIsLoading(true);

      try {
        await selectTenant(tenantId);
        const settings = await getTenantSettings();
        if (isMountedRef.current) {
          const timezone = settings.timezone ?? "UTC";
          setActiveTenantTimezone(timezone);
          setSelectedDate(formatTenantDate(timezone));
          setState((s) => ({ ...s, status: "authenticated", activeTenantName: settings.name ?? null, errorMessage: null }));
        }
      } catch (err) {
        if (!isMountedRef.current) return;

        const msg = err instanceof Error ? err.message : "Tenant selection failed";
        const code = err instanceof AuthRequestError ? err.code : null;

        if (code === "multiple_tenant_selection_required") {
          setState((s) => ({ ...s, status: "tenant-select", errorMessage: null }));
          return;
        }

        if (code === "tenant_not_found") {
          const name = getActiveMemberships(state.user).find((m) => m.tenant_id === tenantId)?.tenant_name ?? "";
          setState((s) => ({
            ...s,
            status: "tenant-select",
            errorMessage: `Tenant "${name}" is not available.`,
          }));
          return;
        }

        setState((s) => ({ ...s, status: "error", activeTenantName: null, errorMessage: msg }));
      } finally {
        if (isMountedRef.current) setIsLoading(false);
      }
    },
    [state.user, isLoading],
  );

  // ---------------------------------------------------------------- logout handler
  const handleLogout = useCallback(async (): Promise<void> => {
    bookingsAbortRef.current?.abort();
    bookingsAbortRef.current = null;
    bookingsRequestRef.current += 1;
    setIsLoading(true);
    try {
      await logoutRequest();
      if (!isMountedRef.current) return;
      setState({ status: "login", user: null, activeTenantName: null, errorMessage: null });
      setActiveTenantTimezone(null);
      setSelectedDate("");
      setBookings([]);
      setBookingStatus("idle");
      setBookingError(null);
      setSelectedBookingId(null);
      setEmail("");
      setPassword("");
      setSelectedFilter("ALL");
    } catch (err) {
      if (!isMountedRef.current) return;
      const msg = err instanceof Error ? err.message : "Sign out failed";
      setState((s) => ({ ...s, status: "error", errorMessage: msg }));
    } finally {
      if (isMountedRef.current) setIsLoading(false);
    }
  }, []);

  // ---------------------------------------------------------------- render date label
  const computedDateLabel = selectedDate ? displayDateLabel(selectedDate, activeTenantTimezone) : "";

  // ---------------------------------------------------------------- renderers
  const activeMemberships = state.user ? getActiveMemberships(state.user) : [];

  function LoginView(): JSX.Element {
    const disabled = isLoading || !email.trim() || !password;
    return (
      <main className="app-main" role="main">
        <h1 className="page-title">Sign in</h1>
        {state.errorMessage && <div className="auth-message error" role="alert">{state.errorMessage}</div>}
        <form className="login-form" aria-label="Login form" onSubmit={(e) => { e.preventDefault(); void handleLogin(); }}>
          <label htmlFor="email-field">Email</label>
          <input id="email-field" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required aria-required="true" className="auth-input" />
          <label htmlFor="password-field">Password</label>
          <input id="password-field" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required aria-required="true" className="auth-input" />
          <button type="submit" disabled={disabled} className="btn-primary auth-button">
            {isLoading ? "Signing in..." : "Sign in"}
          </button>
        </form>
      </main>
    );
  }

  function TenantSelectView(): JSX.Element {
    return (
      <main className="app-main" role="main">
        <h1 className="page-title">Select tenant</h1>
        {state.errorMessage && <div className="auth-message error" role="alert">{state.errorMessage}</div>}
        <p className="tenant-hint">Choose the salon you want to manage:</p>
        <ul className="tenant-list" aria-label="Tenant selection list">
          {activeMemberships.map((m) => (
            <li key={m.tenant_id} className="tenant-item">
              <button type="button" onClick={() => void handleTenantSelect(m.tenant_id)} disabled={isLoading} className="btn-primary tenant-button">
                {isLoading ? "Selecting..." : m.tenant_name}
              </button>
            </li>
          ))}
        </ul>
        <div className="tenant-actions">
          <button type="button" onClick={() => void handleLogout()} disabled={isLoading} className="btn-secondary auth-button">
            Sign out
          </button>
        </div>
      </main>
    );
  }

  function AuthenticatedView(): JSX.Element {
    if (selectedBookingId !== null) {
      return (
        <BookingDetailView
          bookingId={selectedBookingId}
          tenantTimezone={activeTenantTimezone}
          isLoading={isLoading}
          onBack={() => {
            setSelectedBookingId(null);
            setBookingsReloadToken((token) => token + 1);
          }}
          onLogout={() => { void handleLogout(); }}
        />
      );
    }

    return (
      <AdminTodayShell
        activeTenantName={state.activeTenantName}
        tenantTimezone={activeTenantTimezone}
        isLoading={isLoading}
        onLogout={() => { void handleLogout(); }}
        selectedDate={selectedDate}
        dateLabel={computedDateLabel}
        onSelectPrevDay={handleSelectPrevDay}
        onSelectNextDay={handleSelectNextDay}
        onSelectToday={handleSelectToday}
        bookings={bookings}
        bookingStatus={bookingStatus}
        bookingError={bookingError}
        onRetryBookings={() => {
          if (activeTenantTimezone && selectedDate) void loadBookingsForDate(selectedDate);
        }}
        onViewBooking={setSelectedBookingId}
        selectedFilter={selectedFilter}
        onFilterChange={setSelectedFilter}
      />
    );
  }

  function ErrorView(): JSX.Element {
    return (
      <main className="app-main" role="main">
        <h1 className="page-title">Authentication error</h1>
        <div className="auth-message error" role="alert">{state.errorMessage}</div>
        <button type="button" onClick={() => {
          setState({ status: "loading", user: null, activeTenantName: null, errorMessage: null });
          setBootstrapAttempt((attempt) => attempt + 1);
        }} className="btn-primary auth-button">
          Retry authentication
        </button>
      </main>
    );
  }

  function LoadingView(): JSX.Element {
    return (
      <main className="app-main" role="main">
        <h1 className="page-title">Loading...</h1>
        <p style={{ color: "var(--ink-soft)", fontSize: "0.9375rem" }}>Starting Iris Beauty Studio admin...</p>
      </main>
    );
  }

  return (
    <div className="app-shell">
      <header className="app-header" role="banner">
        <span className="brand-name">Iris Beauty Studio</span>
      </header>
      {state.status === "loading" && <LoadingView />}
      {state.status === "login" && <LoginView />}
      {state.status === "tenant-select" && <TenantSelectView />}
      {state.status === "authenticated" && <AuthenticatedView />}
      {state.status === "error" && <ErrorView />}
      <noscript>JavaScript must be enabled for Iris Beauty Studio Admin.</noscript>
    </div>
  );
}

export default App;
