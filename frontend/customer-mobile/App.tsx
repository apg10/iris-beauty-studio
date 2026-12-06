/**
 * Iris Beauty Studio Customer Booking Flow — App entry point.
 *
 * Implements the full service → nail technician → date → slot selection flow using:
 * - Real backend APIs (catalog, staff, availability)
 * - useBookingFlow hook for state management
 * - Reusable booking step components
 * - Stale-response protection via generation tokens
 * - Downstream state clearing on upstream changes
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ActivityIndicator, Linking, SafeAreaView, ScrollView, StatusBar, StyleSheet, TouchableOpacity, View } from 'react-native';
import { Text } from './src/ui/Text';

// ─── Iris Beauty Studio Stitch Light Palette ─────────────────────────
const COLORS = {
  bg: '#FFF8F6',          // Stitch light background
  surface: '#FFFFFF',     // card surface
  text: '#2B1E23',        // primary text
  secondaryText: '#6E5B62', // secondary text
  primary: '#B04A66',      // primary action / accent
  primaryPressed: '#963B55', // Stitch primary hover
  mauve: '#8A6B7D',        // supporting accent
  plum: '#4A2638',         // deep emphasis
  blush: '#FCE8EC',   // selected card tint bg
  border: '#F0DDE0',      // Stitch border token
  selectedBorder: '#B04A66',
  errorBg: '#FDECEA',     // error background tint
  errorText: '#C0392B',   // error text
};

// ─── API Types ──────────────────────────────────────────────────────
import {
  CatalogResponse,
  CatalogError,
  fetchCatalog,
} from './src/api/customerCatalog';

// ─── Booking Flow Hook ──────────────────────────────────────────────
import { useBookingFlow } from './src/hooks/useBookingFlow';
import { useCustomerAuth } from './src/hooks/useCustomerAuth';
import { matchesCurrentAvailabilitySelection } from './src/api/customerAvailability';

// ─── Booking Step Components ────────────────────────────────────────
import { BookingStepService } from './src/components/booking/BookingStepService';
import { BookingStepBarber } from './src/components/booking/BookingStepBarber';
import { BookingStepDate } from './src/components/booking/BookingStepDate';
import { BookingStepSlot } from './src/components/booking/BookingStepSlot';
import { BookingStepLocation } from './src/components/booking/BookingStepLocation';
import { BookingStepReview } from './src/components/booking/BookingStepReview';
import { BookingPaymentScreen } from './src/components/booking/BookingPaymentScreen';
import {
  BookingAuthorization,
  BookingStatusResponse,
  createAuthenticatedBookingCheckout,
  createBookingCheckout,
  fetchAuthenticatedBookingStatus,
  fetchBookingStatus,
} from './src/api/customerBooking';
import { CustomerAuthPanel } from './src/components/CustomerAuthPanel';
import { StorefrontHomeScreen } from './src/screens/StorefrontHomeScreen';
import { ServiceCatalogScreen, ServiceDetailScreen } from './src/screens/ServiceCatalogScreen';
import { colors, radii, shadows, spacing } from './src/ui/tokens';
import {
  formatCustomerCalendarDate,
  formatCustomerTime,
  isValidIanaTimeZone,
} from './src/utils/bookingDateTime';

// ─── Flow Step Enum ─────────────────────────────────────────────────

type FlowStep = 'service' | 'location' | 'barber' | 'date' | 'slot' | 'review';
type StorefrontTab = 'home' | 'services' | 'appointments' | 'profile' | 'booking';

// ─── Main Screen ────────────────────────────────────────────────────
export default function App() {
  const {
    catalogState,
    locations,
    services,
    selectedServiceId,
    setSelectedServiceId,
    staffState,
    eligibleStaff,
    selectedStaffId,
    selectedStaffName,
    setSelectedStaffId,
    locationId,
    setLocationId,
    selectedDate,
    setSelectedDate,
    availabilityState,
    availableSlots,
    selectedSlotStart,
    selectedSlotEnd,
    setSelectedSlotStart,
    bookingContext,
    refreshCatalog,
    isStaffLoading,
    isAvailabilityLoading,
    selectedLocation,
    holdState = { status: 'idle' as const },
    createGuestHold = async () => undefined,
    createAuthenticatedHold = async () => undefined,
  } = useBookingFlow();

  const customerAuth = useCustomerAuth();
  const { sessionToken: customerSessionToken, signOut: signOutCustomer } = customerAuth;

  // Track which flow step we're on
  const [flowStep, setFlowStep] = useState<FlowStep>('service');
  const [activeTab, setActiveTab] = useState<StorefrontTab>('home');
  const [detailServiceId, setDetailServiceId] = useState<number | null>(null);

  type PaymentScreenState =
    | 'idle'
    | 'redirecting'
    | 'processing'
    | 'confirmed'
    | 'cancelled'
    | 'expired'
    | 'refund_initiated'
    | 'refund_failed'
    | 'manual_review'
    | 'manual_pending'
    | 'error';
  const [paymentScreen, setPaymentScreen] = useState<PaymentScreenState>('idle');
  const [paymentMessage, setPaymentMessage] = useState<string | undefined>();
  const [reconciliation, setReconciliation] = useState<BookingStatusResponse['reconciliation']>();
  const checkoutStartedRef = useRef<number | null>(null);
  const holdAuthorizationRef = useRef<BookingAuthorization | null>(null);
  const bookNowInFlightRef = useRef(false);
  const [checkoutRetryNonce, setCheckoutRetryNonce] = useState(0);

  const handleBookNow = useCallback(() => {
    if (bookNowInFlightRef.current) return;
    bookNowInFlightRef.current = true;
    const sessionToken = customerSessionToken;
    holdAuthorizationRef.current = sessionToken
      ? { kind: 'session', token: sessionToken }
      : { kind: 'guest', token: '' };
    const createHold = sessionToken
      ? createAuthenticatedHold(sessionToken)
      : createGuestHold();
    void createHold.finally(() => {
      bookNowInFlightRef.current = false;
    });
  }, [createAuthenticatedHold, createGuestHold, customerSessionToken]);

  useEffect(() => {
    if (holdState.status === 'error') {
      if (holdState.error.status === 401 && customerSessionToken) {
        holdAuthorizationRef.current = null;
        signOutCustomer();
      }
      setPaymentMessage(holdState.error.message);
      setPaymentScreen('error');
      return;
    }
    if (holdState.status !== 'created') return;
    const hold = holdState.data;
    const authorization: BookingAuthorization | null = hold.guest_token
      ? { kind: 'guest', token: hold.guest_token }
      : holdAuthorizationRef.current?.kind === 'session'
        ? holdAuthorizationRef.current
        : customerSessionToken
          ? { kind: 'session', token: customerSessionToken }
          : null;
    if (!authorization) {
      setPaymentMessage('Guest capability token missing. Please try booking again.');
      setPaymentScreen('error');
      return;
    }
    if (Number(hold.due_now_amount) <= 0) {
      setPaymentMessage('El pago se coordinará presencialmente con el salón.');
      setPaymentScreen('manual_pending');
      return;
    }
    if (checkoutStartedRef.current === hold.hold_id) return;
    checkoutStartedRef.current = hold.hold_id;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let active = true;
    setPaymentScreen('redirecting');
    setReconciliation(undefined);

    const poll = async () => {
      if (!active) return;
      const result = authorization.kind === 'session'
        ? await fetchAuthenticatedBookingStatus(hold.hold_id, authorization.token, controller.signal)
        : await fetchBookingStatus(hold.hold_id, authorization.token, controller.signal);
      if (!active || controller.signal.aborted) return;
      if ('error' in result) {
        if (result.error.status === 401 && authorization.kind === 'session') {
          holdAuthorizationRef.current = null;
          signOutCustomer();
        }
        setPaymentMessage(result.error.message);
        setPaymentScreen('error');
        return;
      }
       const reconciliationStatus = result.data.reconciliation?.status;
       if (reconciliationStatus === 'REFUND_INITIATED') setPaymentScreen('refund_initiated');
       else if (reconciliationStatus === 'REFUND_FAILED') setPaymentScreen('refund_failed');
       else if (reconciliationStatus === 'MANUAL_REVIEW') setPaymentScreen('manual_review');
       else if (reconciliationStatus) {
         // Unknown and non-terminal reconciliation states remain processing;
         // never infer a terminal booking state while reconciliation is open.
         setPaymentScreen('processing');
         timer = setTimeout(poll, 2000);
       } else if (result.data.status === 'CONFIRMED') setPaymentScreen('confirmed');
       else if (result.data.status === 'EXPIRED') setPaymentScreen('expired');
       else if (result.data.status === 'RELEASED') setPaymentScreen('cancelled');
       else timer = setTimeout(poll, 2000);
       if (result.data.reconciliation) setReconciliation(result.data.reconciliation);
     };
     const checkoutRequest = authorization.kind === 'session'
       ? createAuthenticatedBookingCheckout(hold.hold_id, authorization.token, controller.signal)
       : createBookingCheckout(hold.hold_id, authorization.token, controller.signal);
     checkoutRequest.then(async (result) => {
       if (!active || controller.signal.aborted) return;
       if ('error' in result) {
         if (result.error.status === 401 && authorization.kind === 'session') {
           holdAuthorizationRef.current = null;
           signOutCustomer();
         }
         setPaymentMessage(result.error.message);
         setPaymentScreen('error');
        return;
      }
      try {
        await Linking.openURL(result.data.checkout_url);
      } catch {
        // Polling remains authoritative if the platform cannot open the URL.
      }
      if (active) {
        setPaymentScreen('processing');
        poll();
      }
    });
    return () => {
      active = false;
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [checkoutRetryNonce, holdState, customerSessionToken, signOutCustomer]);

  // Determine current step label for header (dynamic total when multi-location)
  const totalSteps = locations.length >= 2 ? 6 : 5;

  // Map flow steps to 1-based segment index for the progress indicator
  const getStepIndex = (step: FlowStep): number => {
    if (locations.length >= 2) {
      return { service: 1, location: 2, barber: 3, date: 4, slot: 5, review: 6 }[step];
    }
    return { service: 1, barber: 2, date: 3, slot: 4, review: 5, location: 2 }[step];
  };

  const stepLabels: Record<FlowStep, string> = {
    service: locations.length >= 2 ? 'Paso 1 de 6' : 'Paso 1 de 5',
    location: 'Paso 2 de 6',
    barber: locations.length >= 2 ? 'Paso 3 de 6' : 'Paso 2 de 5',
    date: locations.length >= 2 ? 'Paso 4 de 6' : 'Paso 3 de 5',
    slot: locations.length >= 2 ? 'Paso 5 de 6' : 'Paso 4 de 5',
    review: locations.length >= 2 ? 'Paso 6 de 6' : 'Paso 5 de 5',
  };

  // ─── Service Selection Handlers ───────────────────────────────────

  const handleServiceSelect = useCallback(
    (id: number) => {
      setSelectedServiceId(id);
      setDetailServiceId(null);
      setActiveTab('booking');
      // Auto-advance to nail technician step once service is selected
      if (locations.length >= 2 && locationId === null) {
        setFlowStep('location');
      } else {
        setFlowStep('barber');
      }
    },
    [setSelectedServiceId, locations.length, locationId],
  );

  const openServiceDetail = useCallback((id: number) => {
    setDetailServiceId(id);
    setActiveTab('services');
  }, []);

  // ─── Nail Technician Selection Handlers ───────────────────────────

  const handleBarberSelect = useCallback(
    (id: number) => {
      setSelectedStaffId(id);
      // Auto-advance to date step once nail technician is selected
      setFlowStep('date');
    },
    [setSelectedStaffId],
  );

  // ─── Location Selection Handlers ──────────────────────────────────

  const handleLocationSelect = useCallback(
    (id: number) => {
      setLocationId(id);
      // Auto-advance to nail technician step once location is selected
      setFlowStep('barber');
    },
    [setLocationId],
  );

  // ─── Date Selection Handlers ──────────────────────────────────────

  const handleDateSelect = useCallback(
    (date: string) => {
      setSelectedDate(date);
      // Auto-advance to slot step once date is selected
      setFlowStep('slot');
    },
    [setSelectedDate],
  );

  // ─── Slot Selection Handlers ──────────────────────────────────────

  const handleSlotSelect = useCallback(
    (start: string, end: string) => {
      setSelectedSlotStart(start, end);
      // Stay on slot step to confirm selection
    },
    [setSelectedSlotStart],
  );

  const selectedSlotMatchesAvailability = matchesCurrentAvailabilitySelection(
    availabilityState.status === 'loaded' ? availabilityState.data : null,
    {
      serviceId: bookingContext.serviceId,
      locationId: bookingContext.locationId,
      locationTimezone: selectedLocation?.timezone,
      date: bookingContext.date,
      staffId: bookingContext.staffId,
      slotStart: bookingContext.slotStart,
      slotEnd: bookingContext.slotEnd,
    },
  );
  const hasValidLocationTimezone = isValidIanaTimeZone(selectedLocation?.timezone);
  const hasCompleteBookingSelection =
    bookingContext.serviceId != null &&
    bookingContext.locationId != null &&
    bookingContext.staffId != null &&
    bookingContext.date != null &&
    bookingContext.slotStart != null &&
    bookingContext.slotEnd != null &&
    selectedSlotMatchesAvailability &&
    hasValidLocationTimezone;

  // ─── Navigation Handlers ──────────────────────────────────────────

  const goBack = useCallback(() => {
    if (flowStep === 'location') setFlowStep('service');
    else if (flowStep === 'barber') {
      setFlowStep(locations.length >= 2 ? 'location' : 'service');
    } else if (flowStep === 'date') setFlowStep('barber');
    else if (flowStep === 'slot') setFlowStep('date');
    else if (flowStep === 'review') setFlowStep('slot');
  }, [flowStep, locations.length]);

  const renderBottomNav = () => {
    const items: Array<{ tab: StorefrontTab; label: string; icon: string }> = [
      { tab: 'home', label: 'Inicio', icon: '⌂' },
      { tab: 'services', label: 'Servicios', icon: '✦' },
      { tab: 'appointments', label: 'Mi reserva', icon: '◷' },
      { tab: 'profile', label: 'Perfil', icon: '○' },
    ];

    return (
      <View style={styles.bottomNav} accessibilityRole="tablist">
        {items.map((item) => {
          const selected =
            activeTab === item.tab ||
            (item.tab === 'appointments' && activeTab === 'booking');
          return (
            <TouchableOpacity
              key={item.tab}
              accessibilityRole="tab"
              accessibilityState={{ selected }}
              accessibilityLabel={item.label}
              onPress={() => {
                setDetailServiceId(null);
                setActiveTab(item.tab);
              }}
              style={styles.bottomNavItem}
            >
              <Text style={[styles.bottomNavIcon, selected && styles.bottomNavIconSelected]}>
                {item.icon}
              </Text>
              <Text style={[styles.bottomNavLabel, selected && styles.bottomNavLabelSelected]}>
                {item.label}
              </Text>
            </TouchableOpacity>
          );
        })}
      </View>
    );
  };

  const renderAppointmentsEmpty = () => (
    <View style={styles.placeholderScreen}>
      <Text style={styles.placeholderEyebrow}>MI RESERVA</Text>
      <Text accessibilityRole="header" style={styles.placeholderTitle}>
        Tus citas, en un solo lugar
      </Text>
      <View style={styles.placeholderCard}>
        <Text style={styles.placeholderCardTitle}>Aún no tienes una reserva</Text>
        <Text style={styles.placeholderCardText}>
          Las citas confirmadas aparecerán aquí. Puedes explorar el catálogo
          para comenzar una nueva reserva.
        </Text>
      </View>
      <TouchableOpacity
        accessibilityRole="button"
        accessibilityLabel="Explorar servicios"
        onPress={() => setActiveTab('services')}
        style={styles.placeholderButton}
      >
        <Text style={styles.placeholderButtonText}>Explorar servicios</Text>
      </TouchableOpacity>
    </View>
  );

  const renderProfilePlaceholder = () => (
    <View style={styles.placeholderScreen}>
      <Text style={styles.placeholderEyebrow}>PERFIL</Text>
      <Text accessibilityRole="header" style={styles.placeholderTitle}>
        Tu perfil
      </Text>
      <CustomerAuthPanel auth={customerAuth} />
    </View>
  );

  const renderStorefrontContent = () => {
    if (activeTab === 'services') {
      const detailService = services.find((service) => service.id === detailServiceId);
      if (detailService) {
        return (
          <ServiceDetailScreen
            service={detailService}
            onBack={() => setDetailServiceId(null)}
            onBook={() => handleServiceSelect(detailService.id)}
          />
        );
      }
      return (
        <ServiceCatalogScreen
          services={services}
          onBack={() => setActiveTab('home')}
          onSelect={(service) => openServiceDetail(service.id)}
        />
      );
    }

    if (activeTab === 'appointments') return renderAppointmentsEmpty();
    if (activeTab === 'profile') return renderProfilePlaceholder();

    return (
      <StorefrontHomeScreen
        tenantName={catalogState.status === 'loaded' ? catalogState.data.tenant.name : 'Iris Beauty Studio'}
        locationName={locations.length === 1 ? selectedLocation?.name : undefined}
        onBrowseServices={() => setActiveTab('services')}
      >
        <View
          accessibilityRole="progressbar"
          accessibilityValue={{ now: 1, min: 1, max: totalSteps }}
          style={styles.hiddenProgress}
        />
        <View style={styles.homeServicePreview}>
          <BookingStepService
            services={services}
            selectedId={selectedServiceId}
            onSelect={handleServiceSelect}
            emptyMessage={catalogState.status === 'error' ? catalogState.error.message : undefined}
            compact
          />
        </View>
      </StorefrontHomeScreen>
    );
  };

  // ─── Render Current Step ──────────────────────────────────────────

  const renderCurrentStep = () => {
    switch (flowStep) {
      case 'service':
        return (
          <BookingStepService
            services={services}
            selectedId={selectedServiceId}
            onSelect={handleServiceSelect}
            emptyMessage={catalogState.status === 'error' ? catalogState.error.message : undefined}
          />
        );

      case 'location':
        return (
          <BookingStepLocation
            locations={locations}
            selectedId={locationId}
            onSelect={handleLocationSelect}
          />
        );

      case 'barber': {
        const staffError =
          staffState.status === 'error' ? staffState.error.message : undefined;
        return (
          <BookingStepBarber
            staff={eligibleStaff}
            selectedId={selectedStaffId}
            onSelect={handleBarberSelect}
            loading={isStaffLoading}
            errorMessage={staffError}
          />
        );
      }

      case 'date': {
        const availabilityError =
          availabilityState.status === 'error' ? availabilityState.error.message : undefined;
        return (
          <BookingStepDate
            selectedDate={selectedDate}
            timeZone={selectedLocation?.timezone ?? null}
            onSelect={handleDateSelect}
          />
        );
      }

      case 'slot': {
        const slotError =
          availabilityState.status === 'error' ? availabilityState.error.message : undefined;
        return (
          <BookingStepSlot
            slots={availableSlots}
            selectedStart={selectedSlotStart}
            timeZone={selectedLocation?.timezone ?? null}
            onSelect={handleSlotSelect}
            loading={isAvailabilityLoading}
            errorMessage={slotError}
            emptyMessage={
              availabilityState.status === 'loaded' && availableSlots.length === 0
                ? 'Esta técnica no tiene horarios disponibles para la fecha seleccionada.'
                : undefined
            }
          />
        );
      }

      case 'review': {
        let timeLabel = '';
        if (selectedSlotStart && hasValidLocationTimezone && selectedLocation?.timezone) {
          try {
            timeLabel = formatCustomerTime(selectedSlotStart, selectedLocation.timezone);
          } catch {
            timeLabel = '';
          }
        }

        let dateLabel = bookingContext.date ?? '';
        if (dateLabel) {
          try {
            dateLabel = formatCustomerCalendarDate(dateLabel);
          } catch {
            // Preserve the backend value if it is not a calendar date.
          }
        }

        const selectedService = services.find((s) => s.id === selectedServiceId);
        if (!selectedService) {
          return (
            <View style={styles.missingServiceState} accessibilityRole="alert">
              <Text style={styles.missingServiceTitle}>No se encontró el servicio</Text>
              <Text style={styles.missingServiceMessage}>
                No podemos mostrar el resumen porque el servicio seleccionado ya no está disponible.
              </Text>
              <TouchableOpacity
                accessibilityRole="button"
                accessibilityLabel="Volver a elegir servicio"
                onPress={() => {
                  setFlowStep('service');
                  setActiveTab('booking');
                }}
                style={styles.retryButton}
              >
                <Text style={styles.retryButtonText}>Volver a elegir servicio</Text>
              </TouchableOpacity>
            </View>
          );
        }

        return (
          <BookingStepReview
            serviceName={bookingContext.serviceName ?? ''}
            durationMinutes={selectedService.durationMinutes}
            price={selectedService.price}
            currency={selectedService.currency}
            locationName={selectedLocation?.name ?? ''}
            staffName={bookingContext.staffName ?? ''}
            dateLabel={dateLabel}
            timeLabel={timeLabel}
            dueNow={holdState.status === 'created' ? Number(holdState.data.due_now_amount) : undefined}
            remaining={holdState.status === 'created' ? Number(holdState.data.remaining_amount) : undefined}
            onBookNow={hasCompleteBookingSelection ? handleBookNow : undefined}
            isBooking={holdState.status === 'loading'}
          />
        );
      }

      default:
        return null;
    }
  };

  // ─── Render Selection Summary ─────────────────────────────────────

  const renderSelectionSummary = () => {
    const parts: string[] = [];

    if (bookingContext.serviceName) {
      parts.push(bookingContext.serviceName);
    }
    if (locations.length >= 2 && selectedLocation) {
      parts.push(selectedLocation.name);
    }
    if (selectedStaffName) {
      parts.push(selectedStaffName);
    }
    if (selectedDate) {
      try {
        parts.push(formatCustomerCalendarDate(selectedDate));
      } catch {
        parts.push(selectedDate);
      }
    }
    if (selectedSlotStart) {
      let timeLabel = '';
      if (hasValidLocationTimezone && selectedLocation?.timezone) {
        try {
          timeLabel = formatCustomerTime(selectedSlotStart, selectedLocation.timezone);
        } catch {
          timeLabel = '';
        }
      }
      parts.push(timeLabel);
    }

    if (parts.length === 0) return null;

    return (
      <Text style={styles.selectionSummary}>
        {parts.join(' • ')}
      </Text>
    );
  };

  // ─── Render Continue Button ───────────────────────────────────────

  const renderContinueButton = () => {
    // Only enable continue when all steps are complete
    const isComplete = hasCompleteBookingSelection;

    const isReviewAction = flowStep === 'slot' || flowStep === 'review';
    const isContinueEnabled = isComplete && isReviewAction;

    const onContinue = () => {
      if (!isContinueEnabled) return;

      if (flowStep === 'slot') {
        setFlowStep('review');
        return;
      }

      // Placeholder: will navigate to checkout in a future task
      alert(
        `Booking context preserved:\n` +
          `Servicio: ${bookingContext.serviceId}\n` +
          `Técnica: ${bookingContext.staffId}\n` +
          `Fecha: ${bookingContext.date}\n` +
          `Horario: ${bookingContext.slotStart} → ${bookingContext.slotEnd}`,
      );
    };

    const buttonText = flowStep === 'slot' ? 'Revisar reserva' : 'Continuar al pago';

    return (
      <TouchableOpacity
        accessibilityRole="button"
        accessibilityLabel={buttonText}
        disabled={!isContinueEnabled}
        onPress={onContinue}
        style={[
          styles.continueButton,
          !isContinueEnabled && styles.continueButtonDisabled,
        ]}
      >
        <Text
          style={[
            styles.continueButtonText,
            !isContinueEnabled && styles.continueButtonTextDisabled,
          ]}
        >
          {buttonText}
        </Text>
      </TouchableOpacity>
    );
  };

  // ─── Render Back Button (when not on first step) ──────────────────

  const renderBackButton = () => {
    if (flowStep === 'service') return null;

    return (
      <TouchableOpacity
        accessibilityRole="button"
        accessibilityLabel="Volver"
        onPress={goBack}
        style={styles.backButton}
      >
        <Text style={styles.backButtonText}>← Volver</Text>
      </TouchableOpacity>
    );
  };

  if (paymentScreen !== 'idle') {
    return (
      <BookingPaymentScreen
        state={paymentScreen}
        message={paymentMessage}
        reconciliation={reconciliation}
        onRetry={paymentScreen === 'error' ? () => {
          checkoutStartedRef.current = null;
          setPaymentScreen('idle');
          if (holdState.status === 'created') {
            setCheckoutRetryNonce((nonce) => nonce + 1);
          } else if (holdAuthorizationRef.current?.kind === 'session' && customerSessionToken) {
            void createAuthenticatedHold(customerSessionToken);
          } else {
            void createGuestHold();
          }
        } : undefined}
      />
    );
  }

  // ─── Render Catalog Error State ───────────────────────────────────

  if (catalogState.status === 'error') {
    return (
      <SafeAreaView style={styles.screen}>
        <StatusBar barStyle="dark-content" backgroundColor={COLORS.bg} />
        <View style={styles.errorContainer}>
          <Text style={styles.errorTitle}>No se pudo cargar el catálogo</Text>
          <Text style={styles.errorMessage}>{catalogState.error.message}</Text>
          <TouchableOpacity
            accessibilityRole="button"
            accessibilityLabel="Reintentar"
            onPress={() => {
              refreshCatalog();
            }}
            style={styles.retryButton}
          >
            <Text style={styles.retryButtonText}>Reintentar</Text>
          </TouchableOpacity>
        </View>
      </SafeAreaView>
    );
  }

  // ─── Render Loading State ─────────────────────────────────────────

  if (catalogState.status === 'loading') {
    return (
      <SafeAreaView style={styles.screen}>
        <StatusBar barStyle="dark-content" backgroundColor={COLORS.bg} />
        <View style={styles.loadingContainer}>
          <ActivityIndicator size="large" color={COLORS.primary} />
          <Text style={styles.loadingText}>Cargando servicios…</Text>
        </View>
      </SafeAreaView>
    );
  }

  // ─── Render Booking Unavailable State (zero locations) ──────────────

  if (catalogState.status === 'loaded' && locations.length === 0) {
    return (
      <SafeAreaView style={styles.screen}>
        <StatusBar barStyle="dark-content" backgroundColor={COLORS.bg} />
        <View style={styles.unavailableContainer}>
          <Text style={styles.unavailableTitle}>Reservas no disponibles</Text>
          <Text style={styles.unavailableMessage}>
            Este salón aún no tiene sedes configuradas para reservar.
          </Text>
          <TouchableOpacity
            accessibilityRole="button"
            accessibilityLabel="Reintentar"
            onPress={() => refreshCatalog()}
            style={styles.retryButton}
          >
            <Text style={styles.retryButtonText}>Reintentar</Text>
          </TouchableOpacity>
        </View>
      </SafeAreaView>
    );
  }

  if (activeTab !== 'booking') {
    return (
      <SafeAreaView style={styles.screen}>
        <StatusBar barStyle="dark-content" backgroundColor={COLORS.bg} />
        {renderStorefrontContent()}
        {renderBottomNav()}
      </SafeAreaView>
    );
  }

  // ─── Render Main Flow ─────────────────────────────────────────────

  return (
    <SafeAreaView style={styles.screen}>
      <StatusBar barStyle="dark-content" backgroundColor={COLORS.bg} />

      {/* Header */}
      <View style={styles.header}>
        <View style={styles.headerTopRow}>
          <Text style={styles.brandLabel}>Iris Beauty Studio</Text>
          <Text style={styles.stepLabel}>{stepLabels[flowStep]}</Text>
        </View>

        {/* Booking progress indicator */}
        <View
          role="progressbar"
          aria-valuenow={getStepIndex(flowStep)}
          aria-valuemin={1}
          aria-valuemax={totalSteps}
          accessibilityRole="progressbar"
          accessibilityValue={{
            now: getStepIndex(flowStep),
            min: 1,
            max: totalSteps,
          }}
          style={[
            styles.progressRow,
            locations.length >= 2 && styles.progressRowWide,
          ]}
        >
          {Array.from({ length: totalSteps }, (_, i) => i + 1).map(
            (segment) => (
              <View
                key={segment}
                style={[
                  { flex: 1 },
                  segment <= getStepIndex(flowStep)
                    ? styles.progressSegmentActive
                    : styles.progressSegmentInactive,
                  locations.length >= 2
                    ? styles.progressSegmentWide
                    : styles.progressSegmentNarrow,
                ]}
              />
            ),
          )}
        </View>

        <Text style={styles.pageTitle}>Reserva tu próxima cita</Text>
        {catalogState.status === 'loaded' && (
          <Text style={styles.tenantName}>{catalogState.data.tenant.name}</Text>
        )}
        {locations.length === 1 && selectedLocation ? (
          <View style={styles.locationChip}>
            <Text style={styles.locationChipLabel}>📍 Sede </Text>
            <Text style={styles.locationChipText}>{selectedLocation.name}</Text>
          </View>
        ) : null}
      </View>

      {/* Navigation */}
      <View style={styles.navRow}>
        {renderBackButton()}
      </View>

      {/* Content Area — renders current step */}
      <View style={[styles.contentArea, flowStep === 'review' && styles.reviewContentArea]}>
        {renderCurrentStep()}
      </View>

      {/* Footer / Continue Button */}
      <View style={styles.footer}>
        {renderSelectionSummary()}
        {flowStep !== 'review' && renderContinueButton()}
      </View>
      {renderBottomNav()}
    </SafeAreaView>
  );
}

// ─── Styles ─────────────────────────────────────────────────────────
const styles = StyleSheet.create({
  screen: {
    flex: 1,
    backgroundColor: COLORS.bg,
  },
  header: {
    paddingHorizontal: 24,
    paddingTop: 28,
    paddingBottom: 8,
  },
  headerTopRow: {
    alignItems: 'center',
    flexDirection: 'row',
    justifyContent: 'space-between',
  },
  brandLabel: {
    fontSize: 12,
    fontWeight: '700',
    letterSpacing: 2,
    textTransform: 'uppercase',
    color: COLORS.primary,
    marginBottom: 4,
  },
  stepLabel: {
    fontSize: 13,
    fontWeight: '500',
    color: COLORS.secondaryText,
    marginBottom: 0,
  },
  progressRow: {
    flexDirection: 'row',
    gap: 6,
    marginTop: 8,
    marginBottom: 12,
  },
  progressRowWide: {
    gap: 4,
  },
  progressSegmentNarrow: {
    flex: 1,
    height: 5,
    borderRadius: 3,
  },
  progressSegmentWide: {
    flex: 1,
    height: 3,
    borderRadius: 1.5,
  },
  progressSegmentActive: {
    backgroundColor: COLORS.primary,
  },
  progressSegmentInactive: {
    backgroundColor: COLORS.border,
  },
  pageTitle: {
    fontSize: 26,
    fontWeight: '700',
    color: COLORS.text,
    lineHeight: 32,
  },
  tenantName: {
    fontSize: 14,
    color: COLORS.secondaryText,
    marginTop: 6,
  },
  navRow: {
    paddingHorizontal: 24,
    paddingBottom: 8,
  },
  backButton: {
    paddingVertical: 8,
    paddingHorizontal: 4,
  },
  backButtonText: {
    fontSize: 15,
    fontWeight: '700',
    color: COLORS.primary,
  },
  contentArea: {
    flex: 1,
  },
  reviewContentArea: {
    paddingHorizontal: 0,
  },
  footer: {
    paddingHorizontal: 24,
    paddingTop: 20,
    paddingBottom: 20,
    backgroundColor: COLORS.surface,
    borderTopLeftRadius: radii.xl,
    borderTopRightRadius: radii.xl,
    boxShadow: shadows.nav,
  },
  selectionSummary: {
    fontSize: 14,
    color: COLORS.secondaryText,
    marginBottom: 16,
    lineHeight: 20,
  },
  continueButton: {
    backgroundColor: COLORS.primary,
    borderRadius: radii.full,
    boxShadow: shadows.raised,
    minHeight: 56,
    justifyContent: 'center',
    alignItems: 'center',
  },
  continueButtonDisabled: {
    backgroundColor: COLORS.border,
    boxShadow: 'none',
  },
  continueButtonText: {
    fontSize: 17,
    fontWeight: '700',
    color: '#FFFFFF',
    letterSpacing: 0.3,
  },
  continueButtonTextDisabled: {
    color: COLORS.secondaryText,
  },
  loadingContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    paddingVertical: 60,
  },
  loadingText: {
    marginTop: 12,
    fontSize: 14,
    color: COLORS.secondaryText,
  },
  errorContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    paddingVertical: 60,
    backgroundColor: COLORS.errorBg,
    borderRadius: 12,
    paddingHorizontal: 24,
  },
  errorTitle: {
    fontSize: 17,
    fontWeight: '700',
    color: COLORS.errorText,
    marginBottom: 8,
  },
  errorMessage: {
    fontSize: 14,
    color: COLORS.text,
    textAlign: 'center',
    lineHeight: 20,
    marginBottom: 16,
  },
  retryButton: {
    backgroundColor: COLORS.primary,
    borderRadius: 8,
    paddingHorizontal: 24,
    paddingVertical: 12,
    minHeight: 44,
  },
  retryButtonText: {
    fontSize: 15,
    fontWeight: '700',
    color: '#FFFFFF',
  },
  unavailableContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    paddingVertical: 60,
    backgroundColor: COLORS.errorBg,
    borderRadius: 12,
    paddingHorizontal: 24,
  },
  unavailableTitle: {
    fontSize: 17,
    fontWeight: '700',
    color: COLORS.errorText,
    marginBottom: 8,
  },
  unavailableMessage: {
    fontSize: 14,
    color: COLORS.text,
    textAlign: 'center',
    lineHeight: 20,
    marginBottom: 16,
  },
  missingServiceState: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    paddingHorizontal: 24,
    paddingVertical: 60,
  },
  missingServiceTitle: {
    fontSize: 17,
    fontWeight: '700',
    color: COLORS.errorText,
    marginBottom: 8,
    textAlign: 'center',
  },
  missingServiceMessage: {
    fontSize: 14,
    color: COLORS.text,
    lineHeight: 20,
    marginBottom: 16,
    textAlign: 'center',
  },
  locationChip: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    backgroundColor: COLORS.blush,
    borderRadius: radii.full,
    paddingHorizontal: 12,
    paddingVertical: 4,
    marginTop: 8,
  },
  locationChipLabel: {
    fontSize: 13,
    marginRight: 2,
  },
  locationChipText: {
    fontSize: 13,
    fontWeight: '600',
    color: COLORS.plum,
  },
  hiddenProgress: {
    height: 0,
    opacity: 0,
    width: 0,
  },
  homeServicePreview: {
    minHeight: 260,
    marginTop: -spacing.sm,
  },
  bottomNav: {
    alignItems: 'stretch',
    backgroundColor: colors.surface,
    borderTopLeftRadius: radii.xl,
    borderTopRightRadius: radii.xl,
    boxShadow: shadows.nav,
    flexDirection: 'row',
    justifyContent: 'space-around',
    minHeight: 68,
    paddingBottom: spacing.sm,
    paddingTop: spacing.sm,
  },
  bottomNavItem: {
    alignItems: 'center',
    flex: 1,
    justifyContent: 'center',
    minHeight: 52,
  },
  bottomNavIcon: {
    color: colors.secondaryText,
    fontSize: 21,
    lineHeight: 24,
  },
  bottomNavIconSelected: {
    color: colors.primary,
  },
  bottomNavLabel: {
    color: colors.secondaryText,
    fontSize: 12,
    fontWeight: '600',
    marginTop: 3,
  },
  bottomNavLabelSelected: {
    color: colors.primary,
  },
  placeholderScreen: {
    backgroundColor: colors.background,
    flex: 1,
    padding: spacing.xxl,
  },
  placeholderEyebrow: {
    color: colors.primary,
    fontSize: 12,
    fontWeight: '700',
    letterSpacing: 1.5,
    marginBottom: spacing.sm,
  },
  placeholderTitle: {
    color: colors.text,
    fontSize: 30,
    fontWeight: '700',
    lineHeight: 38,
    marginBottom: spacing.xxl,
  },
  placeholderCard: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: radii.xl,
    borderWidth: 1,
    boxShadow: shadows.card,
    padding: spacing.xl,
  },
  placeholderCardTitle: {
    color: colors.text,
    fontSize: 18,
    fontWeight: '700',
  },
  placeholderCardText: {
    color: colors.secondaryText,
    fontSize: 15,
    lineHeight: 22,
    marginTop: spacing.sm,
  },
  placeholderButton: {
    alignItems: 'center',
    backgroundColor: colors.primary,
    borderRadius: radii.full,
    boxShadow: shadows.raised,
    justifyContent: 'center',
    marginTop: spacing.xxl,
    minHeight: 52,
  },
  placeholderButtonText: {
    color: colors.surface,
    fontSize: 16,
    fontWeight: '700',
  },
});
