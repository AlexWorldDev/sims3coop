using System;
using System.Collections.Generic;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.SimIFace;

namespace Sims3Coop
{
    // The game serializer restores these references to the actual loaded objects.
    // A runtime ObjectGuid, resource or position is not a persistent identity.
    [Persistable]
    public sealed class ObjectIdentityEntry
    {
        public GameObject Object;
        public string Token;
        public ObjectIdentityEntry() { }
    }

    [Persistable]
    public sealed class ObjectIdentityLedger
    {
        public List<ObjectIdentityEntry> Entries = new List<ObjectIdentityEntry>();
        public ObjectIdentityLedger() { }
    }

    public static partial class Coop
    {
        [PersistableStatic] private static ObjectIdentityLedger sIdentityLedger;
        private static readonly Dictionary<GameObject, ObjectIdentityEntry> ObjectIdentities = new Dictionary<GameObject, ObjectIdentityEntry>();
        private static readonly Dictionary<string, GameObject> IdentityObjects = new Dictionary<string, GameObject>();
        private static readonly Random IdentityRandom = new Random(unchecked((int)DateTime.UtcNow.Ticks));

        private static string NewObjectIdentity()
        {
            // The game's reduced mscorlib has no Guid.NewGuid. These are opaque
            // identifiers, not security keys; combine wall-clock ticks with an
            // independent generator and reject any collision in this ledger.
            string token;
            do
            {
                ulong random = ((ulong)(uint)IdentityRandom.Next() << 32) | (uint)IdentityRandom.Next();
                token = DateTime.UtcNow.Ticks.ToString("x16", Inv) + random.ToString("x16", Inv);
            } while (IdentityObjects.ContainsKey(token));
            return token;
        }

        private static bool ValidObjectIdentity(string token)
        {
            if (token == null || token.Length != 32) return false;
            foreach (char ch in token) if (!(ch >= '0' && ch <= '9') && !(ch >= 'a' && ch <= 'f')) return false;
            return true;
        }

        private static void LoadObjectIdentities()
        {
            ObjectIdentities.Clear(); IdentityObjects.Clear();
            if (sIdentityLedger == null) sIdentityLedger = new ObjectIdentityLedger();
            List<ObjectIdentityEntry> live = new List<ObjectIdentityEntry>();
            foreach (ObjectIdentityEntry entry in sIdentityLedger.Entries)
            {
                if (entry == null || entry.Object == null || entry.Object.HasBeenDestroyed) continue;
                if (!ValidObjectIdentity(entry.Token) || ObjectIdentities.ContainsKey(entry.Object) || IdentityObjects.ContainsKey(entry.Token))
                    throw new InvalidOperationException("Invalid or duplicated saved object identity");
                ObjectIdentities.Add(entry.Object, entry); IdentityObjects.Add(entry.Token, entry.Object); live.Add(entry);
            }
            sIdentityLedger.Entries = live;
        }

        private static string ObjectIdentity(GameObject obj)
        {
            ObjectIdentityEntry entry;
            if (ObjectIdentities.TryGetValue(obj, out entry)) return entry.Token;
            if (sIdentityLedger == null) LoadObjectIdentities();
            if (sIdentityLedger.Entries.Count >= 32768) LoadObjectIdentities();
            if (sIdentityLedger.Entries.Count >= 32768) throw new InvalidOperationException("Object identity ledger too large");
            entry = new ObjectIdentityEntry(); entry.Object = obj; entry.Token = NewObjectIdentity();
            sIdentityLedger.Entries.Add(entry); ObjectIdentities.Add(obj, entry); IdentityObjects.Add(entry.Token, obj);
            return entry.Token;
        }

        private static void AdoptObjectIdentity(GameObject obj, string token)
        {
            if (!ValidObjectIdentity(token)) throw new InvalidOperationException("Invalid mirrored object identity");
            GameObject other;
            if (IdentityObjects.TryGetValue(token, out other) && !object.ReferenceEquals(other, obj))
                throw new InvalidOperationException("Mirrored object identity belongs to another object");
            ObjectIdentity(obj);
            ObjectIdentityEntry entry = ObjectIdentities[obj];
            IdentityObjects.Remove(entry.Token); entry.Token = token; IdentityObjects[token] = obj;
        }

        private static void PrimeObjectIdentities()
        {
            LoadObjectIdentities();
            foreach (GameObject obj in CaptureContainment().Entities) if (!(obj is Sim)) ObjectIdentity(obj);
        }

        private static void ForgetObjectIdentities()
        {
            ObjectIdentities.Clear(); IdentityObjects.Clear(); sIdentityLedger = null;
        }
    }
}
