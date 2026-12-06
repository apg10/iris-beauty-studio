/**
 * Booking flow state management hook.
 *
 * Manages the service → nail technician → date → slot selection flow with:
 * - Canonical location semantics (0/1/2+ active locations)
 * - Catalog refresh reconciliation
 * - Deterministic stale-response fencing per effect instance
 * - AbortController cleanup for in-flight requests
 * - Proper React effects (no render-time I/O)
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchCatalog, CatalogResponse, CatalogError, CatalogLocation } from '../api/customerCatalog';
import { fetchStaff, StaffResponse, StaffError } from '../api/customerStaff';
import {
  fetchAvailability,
  AvailabilityResponse,
  AvailabilityError,
  matchesCurrentAvailabilitySelection,
} from '../api/customerAvailability';
import {
  BookingHoldResponse,
  BookingSelection,
  createBookingAttemptKey,
  createAuthenticatedBookingHold,
  createGuestBookingHold,
  BookingApiError,
} from '../api/customerBooking';

// ─── Domain Types ───────────────────────────────────────────────────

export interface BookingService {
  id: number;
  name: string;
  description?: string;
  categoryName?: string | null;
  durationMinutes: number;
  price: number;
  currency: string;
}

export interface BookingStaff {
  id: number;
  display_name: string;
  bio: string;
  avatar_url: string;
}

export interface BookingSlot {
  start_at: string;
  end_at: string;
  staff_member_id: number;
}

// ─── Availability State ─────────────────────────────────────────────

type AvailabilityState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'loaded'; data: AvailabilityResponse }
  | { status: 'error'; error: AvailabilityError };

// ─── Staff State ────────────────────────────────────────────────────

type StaffState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'loaded'; data: StaffResponse }
  | { status: 'error'; error: StaffError };

// ─── Catalog State ──────────────────────────────────────────────────

type CatalogState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'loaded'; data: CatalogResponse }
  | { status: 'error'; error: CatalogError };

export type BookingHoldState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'created'; data: BookingHoldResponse }
  | { status: 'error'; error: BookingApiError };

// ─── Booking Context (preserved for checkout) ────────────────────────

export interface BookingContext {
  serviceId: number | null;
  serviceName: string | null;
  staffId: number | null;
  staffName: string | null;
  date: string | null; // YYYY-MM-DD
  slotStart: string | null; // ISO datetime
  slotEnd: string | null; // ISO datetime
  locationId: number | null;
}

// ─── Hook Return Type ───────────────────────────────────────────────

export interface UseBookingFlowReturn {
  // Catalog state
  catalogState: CatalogState;
  locations: CatalogLocation[];
  selectedLocation: CatalogLocation | null;
  services: BookingService[];
  selectedServiceId: number | null;
  setSelectedServiceId: (id: number | null) => void;

  // Staff state
  staffState: StaffState;
  eligibleStaff: BookingStaff[];
  selectedStaffId: number | null;
  selectedStaffName: string | null;
  setSelectedStaffId: (id: number | null) => void;

  // Location
  locationId: number | null;
  setLocationId: (id: number | null) => void;

  // Date state
  selectedDate: string | null;
  setSelectedDate: (date: string | null) => void;

  // Availability state
  availabilityState: AvailabilityState;
  availableSlots: BookingSlot[];
  selectedSlotStart: string | null;
  selectedSlotEnd: string | null;
  setSelectedSlotStart: (start: string | null, end: string | null) => void;

  // Booking context (preserved for checkout)
  bookingContext: BookingContext;

  // Catalog actions
  refreshCatalog: () => void;

  // Loading states for each step
  isStaffLoading: boolean;
  isAvailabilityLoading: boolean;
  holdState: BookingHoldState;
  createGuestHold: (customer?: BookingSelection['customer']) => Promise<void>;
  createAuthenticatedHold: (sessionToken: string) => Promise<void>;
}

// ─── Hook Implementation ────────────────────────────────────────────

export function useBookingFlow(): UseBookingFlowReturn {
  // ── Catalog state ────────────────────────────────────────────────

  const [catalogState, setCatalogState] = useState<CatalogState>({ status: 'idle' });
  const [selectedLocationId, setSelectedLocationId] = useState<number | null>(null);

  // Stale-response fencing: one generation token per effect instance.
  // A response is accepted only if its generation matches the ref at read-time.
  const catalogGenRef = useRef(0);
  const staffGenRef = useRef(0);
  const availabilityGenRef = useRef(0);

  // Abort controllers
  const catalogAbortRef = useRef<AbortController | null>(null);
  const staffAbortRef = useRef<AbortController | null>(null);
  const availabilityAbortRef = useRef<AbortController | null>(null);

  // Track whether we have done the initial mount effect
  const mountedRef = useRef(true);

  // ── Selection state ──────────────────────────────────────────────

  const [selectedServiceId, setSelectedServiceIdState] = useState<number | null>(null);
  const [selectedStaffId, setSelectedStaffIdState] = useState<number | null>(null);
  const [selectedDate, setSelectedDateState] = useState<string | null>(null);
  const [selectedSlotStart, setSelectedSlotStartState] = useState<string | null>(null);
  const [selectedSlotEnd, setSelectedSlotEndState] = useState<string | null>(null);

  // ── Staff / Availability state ───────────────────────────────────

  const [staffState, setStaffState] = useState<StaffState>({ status: 'idle' });
  const [availabilityState, setAvailabilityState] = useState<AvailabilityState>({ status: 'idle' });
  const [holdState, setHoldState] = useState<BookingHoldState>({ status: 'idle' });
  const holdAttemptRef = useRef<{ signature: string; key: string } | null>(null);
  const holdRequestInFlightRef = useRef(false);

  // ── Downstream clearing helpers (pure, no side effects) ─────────

  const clearDownstreamOnServiceChange = useCallback(() => {
    setSelectedStaffIdState(null);
    setSelectedDateState(null);
    setSelectedSlotStartState(null);
    setSelectedSlotEndState(null);
    setStaffState({ status: 'idle' });
    setAvailabilityState({ status: 'idle' });
    availabilityGenRef.current += 1;
  }, []);

  const clearDownstreamOnLocationChange = useCallback(() => {
    setSelectedStaffIdState(null);
    setSelectedDateState(null);
    setSelectedSlotStartState(null);
    setSelectedSlotEndState(null);
    setStaffState({ status: 'idle' });
    setAvailabilityState({ status: 'idle' });
    staffGenRef.current += 1;
    availabilityGenRef.current += 1;
  }, []);

  const clearDownstreamOnStaffChange = useCallback(() => {
    setSelectedDateState(null);
    setSelectedSlotStartState(null);
    setSelectedSlotEndState(null);
    setAvailabilityState({ status: 'idle' });
    availabilityGenRef.current += 1;
  }, []);

  const clearDownstreamOnDateChange = useCallback(() => {
    setSelectedSlotStartState(null);
    setSelectedSlotEndState(null);
    setAvailabilityState({ status: 'idle' });
    availabilityGenRef.current += 1;
  }, []);

  // ── Services derived from catalog ────────────────────────────────

  const services = (catalogState.status === 'loaded'
    ? catalogState.data.services.map((s) => ({
        id: s.id,
        name: s.name,
        description: s.description,
        categoryName: s.category_name,
        durationMinutes: s.duration_minutes,
        price: parseFloat(s.price),
        currency: s.currency,
      }))
    : []);

  // ── Locations derived from catalog ───────────────────────────────

  const locations = (catalogState.status === 'loaded'
    ? catalogState.data.locations
    : []);

  // selectedLocation is the matching catalog location or null
  const selectedLocation: CatalogLocation | null =
    catalogState.status === 'loaded' && selectedLocationId != null
      ? catalogState.data.locations.find((l) => l.id === selectedLocationId) ?? null
      : null;

  // ── Eligible staff / selected staff name ─────────────────────────

  const eligibleStaff = staffState.status === 'loaded' ? staffState.data.staff : [];

  const selectedStaffName = selectedStaffId
    ? eligibleStaff.find((s) => s.id === selectedStaffId)?.display_name ?? null
    : null;

  // ── availableSlots derived from availability ─────────────────────

  const availableSlots = availabilityState.status === 'loaded' ? availabilityState.data.slots : [];

  // ── Booking context (preserved for checkout) ─────────────────────

  const bookingContext: BookingContext = {
    serviceId: selectedServiceId,
    serviceName: services.find((s) => s.id === selectedServiceId)?.name ?? null,
    staffId: selectedStaffId,
    staffName: selectedStaffName,
    date: selectedDate,
    slotStart: selectedSlotStart,
    slotEnd: selectedSlotEnd,
    locationId: selectedLocationId,
  };

  // ── Catalog Effect ───────────────────────────────────────────────

  useEffect(() => {
    mountedRef.current = true;

    // Abort any in-flight catalog request
    if (catalogAbortRef.current) {
      catalogAbortRef.current.abort();
    }

    const controller = new AbortController();
    catalogAbortRef.current = controller;
    const gen = ++catalogGenRef.current;

    setCatalogState({ status: 'loading' });

    fetchCatalog(controller.signal).then((result) => {
      // Stale-response fence: generation must match
      if (gen !== catalogGenRef.current) return;
      // Unmount guard
      if (!mountedRef.current) return;
      // Abort guard
      if (controller.signal.aborted) return;

      if ('data' in result) {
        setCatalogState({ status: 'loaded', data: result.data });

        const locs = result.data.locations;
        const count = locs.length;

        if (count === 0) {
          // 0 active locations: clear location selection
          setSelectedLocationId(null);
        } else if (count === 1) {
          // 1 active location: auto-select
          setSelectedLocationId(locs[0].id);
        } else {
          // 2+ active locations: preserve explicit selection only if still valid
          if (selectedLocationId != null && !locs.some((l) => l.id === selectedLocationId)) {
            setSelectedLocationId(null);
          }
          // If selection is already valid, do nothing (preserve it)
        }
      } else {
        setCatalogState({ status: 'error', error: result.error });
      }
    });

    return () => {
      mountedRef.current = false;
      controller.abort();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps — intentionally run once on mount

  // ── Catalog Refresh Action ───────────────────────────────────────

  const refreshCatalog = useCallback(() => {
    if (catalogAbortRef.current) {
      catalogAbortRef.current.abort();
    }
    const controller = new AbortController();
    catalogAbortRef.current = controller;
    const gen = ++catalogGenRef.current;

    setCatalogState({ status: 'loading' });

    fetchCatalog(controller.signal).then((result) => {
      if (gen !== catalogGenRef.current) return;
      if (!mountedRef.current) return;
      if (controller.signal.aborted) return;

      if ('data' in result) {
        setCatalogState({ status: 'loaded', data: result.data });

        const locs = result.data.locations;
        const count = locs.length;

        if (count === 0) {
          setSelectedLocationId(null);
        } else if (count === 1) {
          setSelectedLocationId(locs[0].id);
        } else {
          // Preserve explicit selection only if it still exists in new catalog
          if (
            selectedLocationId != null &&
            !locs.some((l) => l.id === selectedLocationId)
          ) {
            clearDownstreamOnLocationChange();
            setSelectedLocationId(null);
          }
        }
      } else {
        setCatalogState({ status: 'error', error: result.error });
      }
    });
  }, [clearDownstreamOnLocationChange, selectedLocationId]);

  // ── Catalog Refresh Effect (on refreshCatalog change) ────────────
  // refreshCatalog is memoized with useCallback([]), so this effect
  // does not fire on every render. The action itself handles the fetch.

  // ── Location Canonical Semantics Effect ──────────────────────────
  // When catalog loads, apply canonical location semantics (handled above).
  // Additionally: if exactly one location auto-selected and service already set,
  // staff effect will trigger naturally because selectedLocationId is now non-null.

  // ── Staff Effect ─────────────────────────────────────────────────

  useEffect(() => {
    const prerequisitesMet = selectedServiceId != null && selectedLocationId != null;

    if (!prerequisitesMet) {
      setStaffState({ status: 'idle' });
      return;
    }

    // Cancel previous request
    if (staffAbortRef.current) {
      staffAbortRef.current.abort();
    }

    const controller = new AbortController();
    staffAbortRef.current = controller;
    const gen = ++staffGenRef.current;

    setStaffState({ status: 'loading' });

    fetchStaff(controller.signal, selectedServiceId, selectedLocationId).then((result) => {
      // Stale-response fence
      if (gen !== staffGenRef.current) return;
      if (!mountedRef.current) return;
      if (controller.signal.aborted) return;

      if ('data' in result) {
        setStaffState({ status: 'loaded', data: result.data });
      } else {
        setStaffState({ status: 'error', error: result.error });
      }
    });

    return () => {
      controller.abort();
    };
  }, [selectedServiceId, selectedLocationId]);

  // ── Availability Effect ──────────────────────────────────────────

  useEffect(() => {
    const prerequisitesMet =
      selectedServiceId != null &&
      selectedLocationId != null &&
      selectedStaffId != null &&
      selectedDate != null;

    if (!prerequisitesMet) {
      setAvailabilityState({ status: 'idle' });
      return;
    }

    // Cancel previous request
    if (availabilityAbortRef.current) {
      availabilityAbortRef.current.abort();
    }

    const controller = new AbortController();
    availabilityAbortRef.current = controller;
    const gen = ++availabilityGenRef.current;

    setAvailabilityState({ status: 'loading' });

    fetchAvailability(controller.signal, selectedServiceId, selectedLocationId, selectedDate, selectedStaffId).then((result) => {
      // Stale-response fence
      if (gen !== availabilityGenRef.current) return;
      if (!mountedRef.current) return;
      if (controller.signal.aborted) return;

      if ('data' in result) {
        setAvailabilityState({ status: 'loaded', data: result.data });
      } else {
        setAvailabilityState({ status: 'error', error: result.error });
      }
    });

    return () => {
      controller.abort();
    };
  }, [selectedServiceId, selectedLocationId, selectedStaffId, selectedDate]);

  // ── Setters ──────────────────────────────────────────────────────

  const setSelectedServiceId = useCallback(
    (id: number | null) => {
      setSelectedServiceIdState(id);
      if (id === null) {
        clearDownstreamOnServiceChange();
        setSelectedLocationId(null);
      } else {
        clearDownstreamOnServiceChange();
        staffGenRef.current += 1;
      }
    },
    [clearDownstreamOnServiceChange],
  );

  const setSelectedStaffId = useCallback(
    (id: number | null) => {
      setSelectedStaffIdState(id);
      if (id === null) {
        clearDownstreamOnStaffChange();
      } else {
        clearDownstreamOnStaffChange();
        availabilityGenRef.current += 1;
      }
    },
    [clearDownstreamOnStaffChange],
  );

  const setSelectedDate = useCallback(
    (date: string | null) => {
      setSelectedDateState(date);
      if (date === null) {
        clearDownstreamOnDateChange();
      } else {
        clearDownstreamOnDateChange();
        availabilityGenRef.current += 1;
      }
    },
    [clearDownstreamOnDateChange],
  );

  const setLocationId = useCallback(
    (id: number | null) => {
      setSelectedLocationId(id);
      if (id == null) {
        clearDownstreamOnLocationChange();
        staffGenRef.current += 1;
      } else {
        clearDownstreamOnLocationChange();
        staffGenRef.current += 1;
      }
    },
    [clearDownstreamOnLocationChange],
  );

  const setSelectedSlotStart = useCallback((start: string | null, end: string | null) => {
    setSelectedSlotStartState(start);
    setSelectedSlotEndState(end);
  }, []);

  const createGuestHold = useCallback(async (customer: BookingSelection['customer'] = { first_name: 'Guest' }) => {
    if (holdRequestInFlightRef.current) return;
    const availability = availabilityState.status === 'loaded' ? availabilityState.data : null;
    const serviceId = bookingContext.serviceId;
    const locationId = bookingContext.locationId;
    const staffId = bookingContext.staffId;
    const date = bookingContext.date;
    const slotStart = bookingContext.slotStart;
    const slotEnd = bookingContext.slotEnd;
    if (!matchesCurrentAvailabilitySelection(availability, {
      serviceId,
      locationId,
      locationTimezone: selectedLocation?.timezone,
      date,
      staffId,
      slotStart,
      slotEnd,
    })) {
      return;
    }
    if (serviceId == null || locationId == null || staffId == null || slotStart == null) return;
    holdRequestInFlightRef.current = true;
    const signature = [
      bookingContext.serviceId,
      bookingContext.locationId,
      bookingContext.staffId,
      bookingContext.slotStart,
    ].join(':');
    let holdAttempt = holdAttemptRef.current;
    if (holdAttempt?.signature !== signature) {
      holdAttempt = { signature, key: createBookingAttemptKey() };
      holdAttemptRef.current = holdAttempt;
    }
    setHoldState({ status: 'loading' });
    try {
    const result = await createGuestBookingHold({
        serviceId,
        locationId,
        staffMemberId: staffId,
        startAt: slotStart,
        customer,
      }, undefined, holdAttempt.key);
      if ('data' in result) setHoldState({ status: 'created', data: result.data });
      else setHoldState({ status: 'error', error: result.error });
    } finally {
      holdRequestInFlightRef.current = false;
    }
  }, [availabilityState, bookingContext, selectedLocation?.timezone]);

  const createAuthenticatedHold = useCallback(async (sessionToken: string) => {
    if (holdRequestInFlightRef.current) return;
    const availability = availabilityState.status === 'loaded' ? availabilityState.data : null;
    const serviceId = bookingContext.serviceId;
    const locationId = bookingContext.locationId;
    const staffId = bookingContext.staffId;
    const date = bookingContext.date;
    const slotStart = bookingContext.slotStart;
    const slotEnd = bookingContext.slotEnd;
    if (!sessionToken || !matchesCurrentAvailabilitySelection(availability, {
      serviceId,
      locationId,
      locationTimezone: selectedLocation?.timezone,
      date,
      staffId,
      slotStart,
      slotEnd,
    })) {
      return;
    }
    if (serviceId == null || locationId == null || staffId == null || slotStart == null) return;
    holdRequestInFlightRef.current = true;
    setHoldState({ status: 'loading' });
    try {
      const result = await createAuthenticatedBookingHold({
        serviceId,
        locationId,
        staffMemberId: staffId,
        startAt: slotStart,
      }, sessionToken);
      if ('data' in result) setHoldState({ status: 'created', data: result.data });
      else setHoldState({ status: 'error', error: result.error });
    } finally {
      holdRequestInFlightRef.current = false;
    }
  }, [availabilityState, bookingContext, selectedLocation?.timezone]);

  // ── Return ───────────────────────────────────────────────────────

  return {
    catalogState,
    locations,
    selectedLocation,
    services,
    selectedServiceId,
    setSelectedServiceId,
    staffState,
    eligibleStaff,
    selectedStaffId,
    selectedStaffName,
    setSelectedStaffId,
    locationId: selectedLocationId,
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
    isStaffLoading: staffState.status === 'loading',
    isAvailabilityLoading: availabilityState.status === 'loading',
    holdState,
    createGuestHold,
    createAuthenticatedHold,
  };
}
