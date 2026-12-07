import {
  collection,
  doc,
  getDoc,
  getDocs,
  orderBy,
  query,
  limit,
  serverTimestamp,
  setDoc,
  writeBatch,
} from 'firebase/firestore';
import { ref, uploadBytes } from 'firebase/storage';
import { getFirebaseServices, isFirebaseStorageConfigured } from './firebase';
import type {
  ActivityEvent,
  ECVEFinding,
  EvidenceFile,
  Investigation,
  TimelineEvent,
  UserProfile,
} from '../types/api';

async function withRetry<T>(fn: () => Promise<T>, retries = 2): Promise<T> {
  let lastErr: unknown;
  for (let attempt = 0; attempt <= retries; attempt++) {
    try {
      return await fn();
    } catch (err) {
      lastErr = err;
      if (attempt < retries) {
        await new Promise((r) => setTimeout(r, 350 * (attempt + 1)));
      }
    }
  }
  throw lastErr;
}

export async function syncUserProfileToFirestore(profile: UserProfile): Promise<void> {
  const { db } = getFirebaseServices();
  if (!db) return;

  await withRetry(async () => {
    await setDoc(
      doc(db, 'users', profile.uid),
      {
        uid: profile.uid,
        email: profile.email,
        displayName: profile.display_name,
        photoURL: profile.photo_url,
        workspaceName: profile.workspace_name,
        role: profile.role,
        storageMode: profile.storage_mode,
        onboardingCompleted: profile.onboarding_completed,
        updatedAt: serverTimestamp(),
      },
      { merge: true }
    );

    await setDoc(
      doc(db, 'users', profile.uid, 'preferences', 'settings'),
      {
        theme: profile.theme_preference,
        defaultTimezone: profile.default_timezone,
        weightSemantic: profile.weight_semantic,
        weightEntity: profile.weight_entity,
        weightTemporal: profile.weight_temporal,
        correlationThreshold: profile.correlation_threshold,
        updatedAt: serverTimestamp(),
      },
      { merge: true }
    );
  });
}

export async function fetchUserProfileFromFirestore(uid: string): Promise<Record<string, unknown> | null> {
  const { db } = getFirebaseServices();
  if (!db) return null;
  const snap = await getDoc(doc(db, 'users', uid));
  return snap.exists() ? snap.data() : null;
}

export async function syncInvestigationToFirestore(uid: string, inv: Investigation): Promise<void> {
  const { db } = getFirebaseServices();
  if (!db) return;

  await withRetry(async () => {
    await setDoc(
      doc(db, 'users', uid, 'investigations', inv.id),
      {
        id: inv.id,
        ownerUid: uid,
        title: inv.title,
        description: inv.description,
        notes: inv.notes,
        status: inv.status,
        isDemo: inv.is_demo,
        evidenceCount: inv.evidence_count,
        findingsCount: inv.finding_count,
        pendingReviewCount: inv.pending_review_count,
        createdAt: inv.created_at,
        updatedAt: inv.updated_at,
        syncedAt: serverTimestamp(),
      },
      { merge: true }
    );
  });
}

export async function syncEvidenceMetadataToFirestore(uid: string, ev: EvidenceFile): Promise<void> {
  const { db } = getFirebaseServices();
  if (!db) return;

  await withRetry(async () => {
    await setDoc(
      doc(db, 'users', uid, 'investigations', ev.investigation_id, 'evidence', ev.id),
      {
        evidenceId: ev.id,
        ownerUid: uid,
        investigationId: ev.investigation_id,
        filename: ev.original_filename,
        fileType: ev.file_format,
        fileSize: ev.file_size,
        sha256: ev.sha256_hash,
        uploadDate: ev.uploaded_at,
        processingStatus: ev.processing_status,
        extractionStatus: ev.extraction_status,
        storageMode: ev.storage_mode,
        cloudStoragePath: ev.cloud_storage_path || null,
        syncedAt: serverTimestamp(),
      },
      { merge: true }
    );
  });
}

export async function syncAnalysisArtifactsToFirestore(
  uid: string,
  investigationId: string,
  findings: ECVEFinding[],
  timelineEvents: TimelineEvent[]
): Promise<void> {
  const { db } = getFirebaseServices();
  if (!db) return;

  await withRetry(async () => {
    const batch = writeBatch(db);
    findings.slice(0, 120).forEach((f) => {
      const fRef = doc(db, 'users', uid, 'investigations', investigationId, 'findings', f.id);
      batch.set(
        fRef,
        {
          findingId: f.id,
          ownerUid: uid,
          findingType: f.ecve_level,
          title: f.title,
          evidenceReferences: f.evidence_ids_json,
          description: f.extracted_information.slice(0, 500),
          algorithmicScore: f.algorithmic_score,
          uncertaintyIndicator: f.uncertainty_indicator,
          reviewStatus: f.review_status,
          reviewerNotes: f.reviewer_notes,
          createdAt: f.created_at,
        },
        { merge: true }
      );
    });

    timelineEvents.slice(0, 120).forEach((evt) => {
      const tRef = doc(db, 'users', uid, 'investigations', investigationId, 'timeline', evt.id);
      batch.set(
        tRef,
        {
          eventId: evt.id,
          ownerUid: uid,
          sourceFilename: evt.source_filename,
          sourceLocation: evt.source_location,
          description: evt.description.slice(0, 400),
          originalTimestamp: evt.original_timestamp,
          normalizedTimestamp: evt.normalized_timestamp,
          timestampStatus: evt.timestamp_status,
          reviewStatus: evt.review_status,
        },
        { merge: true }
      );
    });
    await batch.commit();
  });
}

export async function syncActivityToFirestore(uid: string, act: ActivityEvent): Promise<void> {
  const { db } = getFirebaseServices();
  if (!db) return;
  await withRetry(async () => {
    await setDoc(
      doc(db, 'users', uid, 'activity', act.id),
      {
        id: act.id,
        ownerUid: uid,
        investigationId: act.investigation_id || null,
        eventType: act.event_type,
        title: act.title,
        targetId: act.target_id || null,
        actorEmail: act.actor_email,
        createdAt: act.created_at,
      },
      { merge: true }
    );
  });
}

export async function fetchRecentInvestigationsFromFirestore(uid: string): Promise<Array<Record<string, unknown>>> {
  const { db } = getFirebaseServices();
  if (!db) return [];
  const q = query(
    collection(db, 'users', uid, 'investigations'),
    orderBy('updatedAt', 'desc'),
    limit(25)
  );
  const snap = await getDocs(q);
  return snap.docs.map((d) => d.data());
}

export async function uploadEvidenceToCloudStorage(
  uid: string,
  investigationId: string,
  file: File
): Promise<string> {
  if (!isFirebaseStorageConfigured()) {
    throw new Error('Firebase Storage bucket is not configured for Cloud Evidence Mode.');
  }
  const { storage } = getFirebaseServices();
  if (!storage) {
    throw new Error('Firebase Storage failed to initialize.');
  }
  const safeName = file.name.replace(/[^A-Za-z0-9._-]+/g, '_');
  const storagePath = `users/${uid}/evidence/${investigationId}/${Date.now()}_${safeName}`;
  const storageRef = ref(storage, storagePath);
  await uploadBytes(storageRef, file, {
    contentType: file.type || 'application/octet-stream',
    customMetadata: {
      ownerUid: uid,
      investigationId,
      originalName: safeName,
    },
  });
  return storagePath;
}
