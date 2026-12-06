import { useEffect, useRef, useState } from "react";

import {
  AccessDeniedError,
  checkInBooking,
  completeBooking,
  fetchBookingDetail,
  markNoShowBooking,
  NetworkOrServerError,
  startServiceBooking,
  TenantContextRequiredError,
  type BookingDetail,
} from "./bookings";

interface BookingDetailViewProps {
  bookingId: number;
  tenantTimezone: string | null;
  isLoading: boolean;
  onBack: () => void;
  onLogout: () => void;
}

function formatDateTime(value: string, timezone: string | null): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;

  try {
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: timezone || "UTC",
    }).format(date);
  } catch {
    return value;
  }
}

function detailErrorMessage(error: unknown): string {
  if (error instanceof AccessDeniedError) return "Access denied. Check your session.";
  if (error instanceof TenantContextRequiredError) {
    return "Multiple tenant selection required. Select a tenant before viewing booking details.";
  }
  if (error instanceof NetworkOrServerError && error.status === 404) {
    return "Booking not available.";
  }
  return error instanceof Error ? error.message : "Could not load booking details.";
}

export function BookingDetailView({
  bookingId,
  tenantTimezone,
  isLoading,
  onBack,
  onLogout,
}: BookingDetailViewProps): JSX.Element {
  const [booking, setBooking] = useState<BookingDetail | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [retryAttempt, setRetryAttempt] = useState(0);
  const [isCheckingIn, setIsCheckingIn] = useState(false);
  const [checkInError, setCheckInError] = useState<string | null>(null);
  const checkInControllerRef = useRef<AbortController | null>(null);
  const isCheckingInRef = useRef(false);
  const [isStartingService, setIsStartingService] = useState(false);
  const [startServiceError, setStartServiceError] = useState<string | null>(null);
  const startServiceControllerRef = useRef<AbortController | null>(null);
  const isStartingServiceRef = useRef(false);
  const [isCompleting, setIsCompleting] = useState(false);
  const [completeError, setCompleteError] = useState<string | null>(null);
  const completeControllerRef = useRef<AbortController | null>(null);
  const isCompletingRef = useRef(false);
  const [isMarkingNoShow, setIsMarkingNoShow] = useState(false);
  const [noShowError, setNoShowError] = useState<string | null>(null);
  const noShowControllerRef = useRef<AbortController | null>(null);
  const isMarkingNoShowRef = useRef(false);
  const backButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    backButtonRef.current?.focus();
  }, [bookingId]);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;

    setBooking(null);
    setStatus("loading");
    setErrorMessage(null);
    setCheckInError(null);
    setIsCheckingIn(false);
    isCheckingInRef.current = false;
    setStartServiceError(null);
    setIsStartingService(false);
    isStartingServiceRef.current = false;
    setCompleteError(null);
    setIsCompleting(false);
    isCompletingRef.current = false;
    setNoShowError(null);
    setIsMarkingNoShow(false);
    isMarkingNoShowRef.current = false;

    fetchBookingDetail(bookingId, controller.signal).then(
      (result) => {
        if (!active) return;
        setBooking(result);
        setStatus("ready");
      },
      (error: unknown) => {
        if (!active || controller.signal.aborted) return;
        setErrorMessage(detailErrorMessage(error));
        setStatus("error");
      },
    );

    return () => {
      active = false;
      controller.abort();
      checkInControllerRef.current?.abort();
      startServiceControllerRef.current?.abort();
      completeControllerRef.current?.abort();
      noShowControllerRef.current?.abort();
    };
  }, [bookingId, retryAttempt]);

  const retry = (): void => {
    setBooking(null);
    setStatus("loading");
    setErrorMessage(null);
    setRetryAttempt((attempt) => attempt + 1);
  };

  const handleCheckIn = async (): Promise<void> => {
    if (!booking || isCheckingInRef.current) return;

    setIsCheckingIn(true);
    setCheckInError(null);
    isCheckingInRef.current = true;
    checkInControllerRef.current = new AbortController();

    try {
      const updated = await checkInBooking(booking.id, checkInControllerRef.current.signal);
      setBooking(updated);
      setStatus("ready");
    } catch (err: unknown) {
      if (checkInControllerRef.current?.signal.aborted) return;
      if (err instanceof Error && (err.message.includes("Abort") || err.name === "AbortError")) return;
      setCheckInError(err instanceof Error ? err.message : "Check-in failed.");
    } finally {
      setIsCheckingIn(false);
      isCheckingInRef.current = false;
      checkInControllerRef.current = null;
    }
  };

  const handleStartService = async (): Promise<void> => {
    if (!booking || isStartingServiceRef.current) return;

    setIsStartingService(true);
    setStartServiceError(null);
    isStartingServiceRef.current = true;
    startServiceControllerRef.current = new AbortController();

    try {
      const updated = await startServiceBooking(booking.id, startServiceControllerRef.current.signal);
      setBooking(updated);
      setStatus("ready");
    } catch (err: unknown) {
      if (startServiceControllerRef.current?.signal.aborted) return;
      if (err instanceof Error && (err.message.includes("Abort") || err.name === "AbortError")) return;
      setStartServiceError(err instanceof Error ? err.message : "Start service failed.");
    } finally {
      setIsStartingService(false);
      isStartingServiceRef.current = false;
      startServiceControllerRef.current = null;
    }
  };

  const handleComplete = async (): Promise<void> => {
    if (!booking || isCompletingRef.current) return;

    setIsCompleting(true);
    setCompleteError(null);
    isCompletingRef.current = true;
    completeControllerRef.current = new AbortController();

    try {
      const updated = await completeBooking(booking.id, completeControllerRef.current.signal);
      setBooking(updated);
      setStatus("ready");
    } catch (err: unknown) {
      if (completeControllerRef.current?.signal.aborted) return;
      if (err instanceof Error && (err.message.includes("Abort") || err.name === "AbortError")) return;
      setCompleteError(err instanceof Error ? err.message : "Complete failed.");
    } finally {
      setIsCompleting(false);
      isCompletingRef.current = false;
      completeControllerRef.current = null;
    }
  };

  const handleMarkNoShow = async (): Promise<void> => {
    if (!booking || isMarkingNoShowRef.current) return;

    setIsMarkingNoShow(true);
    setNoShowError(null);
    isMarkingNoShowRef.current = true;
    noShowControllerRef.current = new AbortController();

    try {
      const updated = await markNoShowBooking(booking.id, noShowControllerRef.current.signal);
      setBooking(updated);
      setStatus("ready");
    } catch (err: unknown) {
      if (noShowControllerRef.current?.signal.aborted) return;
      if (err instanceof Error && (err.message.includes("Abort") || err.name === "AbortError")) return;
      setNoShowError(err instanceof Error ? err.message : "Mark no-show failed.");
    } finally {
      setIsMarkingNoShow(false);
      isMarkingNoShowRef.current = false;
      noShowControllerRef.current = null;
    }
  };

  return (
    <main className="app-main booking-detail-view" role="main" aria-labelledby="booking-detail-title">
      <div className="detail-toolbar">
        <button ref={backButtonRef} type="button" className="btn-secondary" onClick={onBack}>
          Back to Today
        </button>
        <button type="button" onClick={onLogout} disabled={isLoading} className="btn-secondary">
          {isLoading ? "Signing out..." : "Sign out"}
        </button>
      </div>
      <h1 className="page-title" id="booking-detail-title">Booking details</h1>

      {status === "loading" && (
        <section className="empty-state-panel" role="status" aria-live="polite">
          Loading booking details...
        </section>
      )}

      {status === "error" && (
        <section className="empty-state-panel" role="alert">
          <p>{errorMessage}</p>
          <div className="detail-error-actions">
            <button type="button" className="btn-primary auth-button" onClick={retry}>
              Retry
            </button>
            <button type="button" className="btn-secondary auth-button" onClick={onBack}>
              Back to Today
            </button>
          </div>
        </section>
      )}

      {status === "ready" && booking && booking.id === bookingId && (
        <article className="booking-detail-card">
          <div className="detail-heading-row">
            <div>
              <p className="detail-eyebrow">Booking #{booking.id}</p>
              <h2>{booking.customer_display_name}</h2>
            </div>
            <span className={`booking-status status-${booking.status.toLowerCase().replace(/_/g, "-")}`}>{booking.status}</span>
          </div>

          {booking.status === "CONFIRMED" && (
            <div className="detail-action-row">
              <button
                type="button"
                className="btn-primary"
                data-testid="check-in-button"
                onClick={handleCheckIn}
                disabled={isCheckingIn}
                aria-busy={isCheckingIn}
              >
                {isCheckingIn ? "Checking in..." : "Check in"}
              </button>
            </div>
          )}

          {checkInError && (
            <div className="detail-checkin-error" role="alert">
              <p>{checkInError}</p>
              <button type="button" className="btn-secondary" onClick={handleCheckIn}>
                Retry
              </button>
            </div>
          )}

          {(booking.status === "CONFIRMED" || booking.status === "CHECKED_IN") && (
            <div className="detail-action-row">
              <button
                type="button"
                className="btn-secondary btn-quiet"
                data-testid="mark-no-show-button"
                onClick={handleMarkNoShow}
                disabled={isMarkingNoShow}
                aria-busy={isMarkingNoShow}
              >
                {isMarkingNoShow ? "Marking no-show..." : "Mark no-show"}
              </button>
            </div>
          )}

          {noShowError && (
            <div className="detail-mark-no-show-error" role="alert">
              <p>{noShowError}</p>
              <button type="button" className="btn-secondary" onClick={handleMarkNoShow}>
                Retry
              </button>
            </div>
          )}

          <dl className="booking-detail-list">
            <div>
              <dt>When</dt>
              <dd>{formatDateTime(booking.start_at, tenantTimezone)} - {formatDateTime(booking.end_at, tenantTimezone)}</dd>
            </div>
            <div>
              <dt>Duration</dt>
              <dd>{booking.total_duration_minutes} minutes</dd>
            </div>
            <div>
              <dt>Nail technician</dt>
              <dd>{booking.staff_display_name}</dd>
            </div>
            <div>
              <dt>Services</dt>
              <dd>
                <ul className="detail-service-list">
                  {booking.services.map((service, index) => (
                    <li key={`${service.service_id}-${index}`}>
                      <span>{service.service_name_snapshot} ({service.duration_minutes_snapshot} min; buffers {service.buffer_before_minutes_snapshot}/{service.buffer_after_minutes_snapshot} min)</span>
                      <span>{service.price_snapshot} {booking.currency}</span>
                    </li>
                  ))}
                </ul>
              </dd>
            </div>
          </dl>

          {booking.status === "CHECKED_IN" && (
            <div className="detail-action-row">
              <button
                type="button"
                className="btn-primary"
                data-testid="start-service-button"
                onClick={handleStartService}
                disabled={isStartingService}
                aria-busy={isStartingService}
              >
                {isStartingService ? "Starting service..." : "Start service"}
              </button>
            </div>
          )}

          {startServiceError && (
            <div className="detail-start-service-error" role="alert">
              <p>{startServiceError}</p>
              <button type="button" className="btn-secondary" onClick={handleStartService}>
                Retry
              </button>
            </div>
          )}

          {booking.status === "IN_SERVICE" && (
            <div className="detail-action-row">
              <button
                type="button"
                className="btn-primary"
                data-testid="complete-button"
                onClick={handleComplete}
                disabled={isCompleting}
                aria-busy={isCompleting}
              >
                {isCompleting ? "Completing..." : "Complete"}
              </button>
            </div>
          )}

          {completeError && (
            <div className="detail-complete-error" role="alert">
              <p>{completeError}</p>
              <button type="button" className="btn-secondary" onClick={handleComplete}>
                Retry
              </button>
            </div>
          )}

          <section className="detail-payment" aria-labelledby="payment-summary-title">
            <h2 id="payment-summary-title">Payment summary</h2>
            <dl className="booking-detail-list">
              <div><dt>Total</dt><dd>{booking.subtotal_amount} {booking.currency}</dd></div>
              <div><dt>Deposit required</dt><dd>{booking.deposit_required_amount} {booking.currency}</dd></div>
              <div><dt>Deposit paid</dt><dd>{booking.deposit_paid_amount} {booking.currency}</dd></div>
              <div><dt>Paid</dt><dd>{booking.payment_summary.paid_amount} {booking.currency}</dd></div>
              <div><dt>Remaining</dt><dd>{booking.payment_summary.remaining_amount} {booking.currency}</dd></div>
              <div><dt>Payment status</dt><dd>{booking.payment_summary.payment_status_summary}</dd></div>
            </dl>
          </section>

          <dl className="booking-detail-list detail-audit-list">
            <div><dt>Created by</dt><dd>{booking.created_by_type}</dd></div>
            <div><dt>Created</dt><dd>{formatDateTime(booking.created_at, tenantTimezone)}</dd></div>
            <div><dt>Updated</dt><dd>{formatDateTime(booking.updated_at, tenantTimezone)}</dd></div>
          </dl>
        </article>
      )}
    </main>
  );
}
