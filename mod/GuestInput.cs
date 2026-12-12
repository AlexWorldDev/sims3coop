using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Autonomy;
using Sims3.Gameplay.CAS;
using Sims3.Gameplay.Core;
using Sims3.Gameplay.Interactions;
using Sims3.SimIFace;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private static Type sGateType;
        private static int sApplyDepth;
        private static ulong sGuestHousehold;
        private static long sIntentSequence;
        private static readonly SortedDictionary<long, string> GuestIntents = new SortedDictionary<long, string>();
        private static string sGuestFault;
        private static int sSpeedVote = -1;
        private static readonly Dictionary<Sim, bool> FrozenGuests = new Dictionary<Sim, bool>();
        private static void SuppressGuestMotives()
        {
            if (sNativeRole != "guest") return;
            foreach (Sim sim in LotManager.Actors) if (sim != null && sim.Motives != null && !FrozenGuests.ContainsKey(sim))
            { sim.Motives.FreezeDecayEverythingExcept(true); FrozenGuests.Add(sim, true); }
        }

        private static bool GateAvailable()
        {
            Type type = typeof(InteractionInstance).Assembly.GetType("Sims3Coop.Injected.AuthorityGate", false);
            if (type == null) return false;
            FieldInfo version = type.GetField("Version");
            return version != null && Convert.ToInt32(version.GetValue(null)) == 4 && type.GetField("HudList") != null && type.GetField("Alarm") != null && type.GetField("Execute") != null &&
                type.GetField("Queue") != null && type.GetField("Heartbeat") != null && type.GetField("Funds") != null && type.GetField("Speed") != null && type.GetField("Inventory") != null;
        }

        private static void ConfigureGate(bool guest)
        {
            if (!guest)
            {
                if (sGateType != null)
                {
                    sGateType.GetField("Queue").SetValue(null, null);
                    FieldInfo route = sGateType.GetField("ReplaceRoute");
                    if (route != null) route.SetValue(null, null);
                    sGateType.GetField("Heartbeat").SetValue(null, null);
                    sGateType.GetField("Funds").SetValue(null, null);
                    sGateType.GetField("Speed").SetValue(null, null);
                    sGateType.GetField("Inventory").SetValue(null, null);
                    sGateType.GetField("Alarm").SetValue(null, null);
                    sGateType.GetField("Execute").SetValue(null, null);
                    ConfigureHud(sGateType, false);
                }
                sGateType = null;
                return;
            }
            if (!GateAvailable()) throw new InvalidOperationException("Queue/heartbeat/funds/speed/inventory engine hooks are not installed");
            sGateType = typeof(InteractionInstance).Assembly.GetType("Sims3Coop.Injected.AuthorityGate");
            sGateType.GetField("Queue").SetValue(null, new Predicate<object>(GuestQueueGate));
            sGateType.GetField("Heartbeat").SetValue(null, new Predicate<object>(GuestEffectsGate));
            sGateType.GetField("Funds").SetValue(null, new Predicate<object>(GuestEffectsGate));
            sGateType.GetField("Inventory").SetValue(null, new Predicate<object>(GuestEffectsGate));
            sGateType.GetField("Alarm").SetValue(null, new Predicate<object>(GuestAlarmGate));
            sGateType.GetField("Execute").SetValue(null, new Predicate<object>(GuestExecutionGate));
            ConfigureHud(sGateType, true);
        }

        private static bool GuestExecutionGate(object ignored) { return sNativeRole != "guest"; }
        private static bool GuestAlarmGate(object value)
        {
            if (sNativeRole != "guest") return true;
            Delegate callback = value as Delegate;
            if (callback == null || callback.Method.DeclaringType == null) return false;
            string type = callback.Method.DeclaringType.FullName;
            return type.StartsWith("Sims3.UI.") || (type == "Sims3.Gameplay.UI.HudModel" && callback.Method.Name == "OnMinuteChanged");
        }

        private static long OfferGuestIntent(string intent)
        {
            if (GuestIntents.Count >= 128 || Encoding.UTF8.GetByteCount(intent) > 5500) throw new InvalidOperationException("Guest input backlog or payload limit exceeded");
            sIntentSequence++; GuestIntents.Add(sIntentSequence, sIntentSequence.ToString(Inv) + "\t" + intent); return sIntentSequence;
        }

        private static bool GuestEffectsGate(object ignored) { return sNativeRole != "guest" || sApplyDepth > 0; }

        private static void ConfigureSpeedCapture()
        {
            if (!GateAvailable()) return;
            sGateType = typeof(InteractionInstance).Assembly.GetType("Sims3Coop.Injected.AuthorityGate");
            sGateType.GetField("Speed").SetValue(null, new Predicate<object>(CaptureSpeedVote));
            FieldInfo replace = sGateType.GetField("ReplaceRoute");
            if (sNativeRole == "host" && replace != null)
            {
                sGateType.GetField("Queue").SetValue(null, new Predicate<object>(HostQueueGate));
                replace.SetValue(null, new Predicate<object>(AllowRouteReplacement));
            }
        }

        private const int UserDirectedFlag = 0x40, ContinuationFlag = 0x08, AutonomousFlag = 0x01;
        private static readonly FieldInfo InteractionFlagsField = typeof(InteractionInstance).GetField("mFlags",
            BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        private static int RouteFlags(InteractionInstance route)
        {
            if (InteractionFlagsField == null) throw new InvalidOperationException("Interaction flags field unavailable");
            return Convert.ToInt32(InteractionFlagsField.GetValue(route));
        }

        private static bool PlayerClick(InteractionInstance entry)
        {
            return (RouteFlags(entry) & (UserDirectedFlag | ContinuationFlag | AutonomousFlag)) == UserDirectedFlag;
        }

        // The pie menu sets UserDirected separately from priority. TS3 scans
        // every adjacent pair again on later inserts, so the bit has to stay
        // on this instance for its full lifetime in the game queue.
        private static void MarkPlayerRoute(Terrain.GoHere route)
        {
            int flags = RouteFlags(route);
            if ((flags & (AutonomousFlag | ContinuationFlag)) != 0)
                throw new InvalidOperationException("Expected a direct player route");
            Type type = InteractionFlagsField.FieldType;
            object value = type.IsEnum ? Enum.ToObject(type, flags | UserDirectedFlag) : Convert.ChangeType(flags | UserDirectedFlag, type, Inv);
            InteractionFlagsField.SetValue(route, value);
        }

        private static bool DirectedRoute(object candidate)
        {
            Terrain.GoHere route = candidate as Terrain.GoHere;
            if (route == null || route.GetPriority().Level != InteractionPriorityLevel.UserDirected) return false;
            return InteractionFlagsField != null && PlayerClick(route);
        }

        // GoHere.Init lowers the priority by one and ShouldReplace coalesces
        // consecutive routes. In a shared queue both players' clicks must survive.
        private static bool HostQueueGate(object candidate)
        {
            if (sNativeRole == "host" && DirectedRoute(candidate))
            {
                Terrain.GoHere route = (Terrain.GoHere)candidate;
                InteractionPriority normal = new InteractionPriority(InteractionPriorityLevel.UserDirected);
                if (route.GetPriority().Value == normal.Value - 1f) route.SetPriority(normal);
            }
            return true;
        }

        private static bool AllowRouteReplacement(object candidate)
        {
            return sNativeRole != "host" || !DirectedRoute(candidate);
        }

        private static bool CaptureSpeedVote(object value)
        {
            if (sNativeRole == "off" || sApplyDepth > 0) return true;
            int speed = Convert.ToInt32(value);
            if (speed >= 0 && speed <= 3) sSpeedVote = speed;
            return false;
        }

        // Called BEFORE the engine inserts anything into a guest's interaction queue.
        // Never allow the guest's owned family to run a second local simulation.
        private static bool GuestQueueGate(object candidate)
        {
            if (sNativeRole != "guest" || sApplyDepth > 0) return true;
            try
            {
                InteractionInstance entry = candidate as InteractionInstance;
                if (entry == null) return false;
                Sim actor = entry.InstanceActor as Sim;
                if (actor == null || actor.SimDescription == null || actor.Household == null || actor.Household.HouseholdId != sGuestHousehold) return false;
                if (!PlayerClick(entry)) return false;
                if (GuestIntents.Count >= 128) { sGuestFault = "Input backlog full; no input was executed locally"; return false; }
                string actorId = actor.SimDescription.SimDescriptionId.ToString(Inv);
                string definition = entry.InteractionDefinition.GetType().FullName;
                string intent;
                if (entry is Terrain.GoHere)
                {
                    Vector3 destination;
                    if (!TryRouteDestination(entry, out destination)) { sGuestFault = "Route destination unavailable"; return false; }
                    intent = "go_here\t" + actorId + "\t" + F(destination.x) + "\t" + F(destination.y) + "\t" + F(destination.z);
                }
                else
                {
                    GameObjectTarget target = TargetIdentity(entry.Target);
                    if (target == null) { sGuestFault = "Interaction target not bound to host"; return false; }
                    intent = "interact\t" + actorId + "\t" + target.Id + "\t" + B64(definition);
                    intent += "\t" + Choice(entry.InteractionDefinition, actor, entry.Target, entry.InteractionObjectPair) + "\t" + CaptureSelected(entry);
                }
                OfferGuestIntent(intent);
            }
            catch (Exception ex) { sGuestFault = "Input capture failed: " + ex.GetType().Name; }
            return false;
        }

        private sealed class GameObjectTarget { public string Id; }
        private static GameObjectTarget TargetIdentity(object value)
        {
            Sims3.Gameplay.Abstracts.GameObject target = value as Sims3.Gameplay.Abstracts.GameObject;
            if (target == null) return null;
            Sim sim = target as Sim;
            if (sim != null && sim.SimDescription != null) { GameObjectTarget found = new GameObjectTarget(); found.Id = sim.SimDescription.SimDescriptionId.ToString(Inv); return found; }
            string id;
            if (!NativeIds.TryGetValue(target, out id)) return null;
            GameObjectTarget result = new GameObjectTarget(); result.Id = id; return result;
        }

        private static bool TryRouteDestination(InteractionInstance entry, out Vector3 position)
        {
            // Known engine spellings only. Never fall back to Terrain.Singleton.Position.
            foreach (string name in new string[] { "mDestination", "Destination" })
            {
                for (Type type = entry.GetType(); type != null; type = type.BaseType)
                {
                    FieldInfo field = type.GetField(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly);
                    if (field != null && field.FieldType == typeof(Vector3)) { position = (Vector3)field.GetValue(entry); return true; }
                }
            }
            position = new Vector3(); return false;
        }

        private static string PollGuestInput()
        {
            if (sGuestFault != null) { string fault = sGuestFault; sGuestFault = null; return B64("E\t" + B64(fault) + "\n"); }
            StringBuilder output = new StringBuilder();
            int count = 0;
            int bytes = 0;
            foreach (KeyValuePair<long, string> pair in GuestIntents)
            {
                if (++count > 8) break;
                bytes += Encoding.UTF8.GetByteCount(pair.Value) + 1;
                if (bytes > 6000) break;
                output.Append(pair.Value).Append('\n');
            }
            return B64(output.ToString());
        }

        private static void AckGuestInput(long sequence)
        {
            if (sequence < 0 || sequence > sIntentSequence) throw new InvalidOperationException("Invalid input acknowledgement");
            List<long> remove = new List<long>();
            foreach (long id in GuestIntents.Keys) if (id <= sequence) remove.Add(id);
            foreach (long id in remove) GuestIntents.Remove(id);
            List<string> cancelled = new List<string>();
            foreach (KeyValuePair<string, long> item in HudCancels) if (item.Value <= sequence) cancelled.Add(item.Key);
            foreach (string key in cancelled) HudCancels.Remove(key);
        }
    }
}
