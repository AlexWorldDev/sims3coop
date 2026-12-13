using System;
using System.Collections.Generic;
using System.Text;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Core;
using Sims3.Gameplay.Interfaces;
using Sims3.SimIFace;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private sealed class ContainmentCapture
        {
            public readonly List<GameObject> Entities = new List<GameObject>();
            public readonly List<string> Rows = new List<string>();
            public readonly Dictionary<string, string> Owners = new Dictionary<string, string>();
        }

        private static ContainmentCapture CaptureContainment()
        {
            ContainmentCapture capture = new ContainmentCapture();
            using (IEnumerator<int> scan = ScanContainment(capture)) while (scan.MoveNext()) { }
            return capture;
        }

        private static IEnumerator<int> ScanContainment(ContainmentCapture capture)
        {
            Queue<GameObject> pending = new Queue<GameObject>();
            Dictionary<GameObject, bool> seen = new Dictionary<GameObject, bool>();
            Dictionary<Sims3.Gameplay.Inventory, bool> inventories = new Dictionary<Sims3.Gameplay.Inventory, bool>();
            Dictionary<string, string> owners = capture.Owners;
            int work = 0;
            foreach (Sim sim in LotManager.Actors) if (sim != null) pending.Enqueue(sim);
            foreach (GameObject obj in Sims3.Gameplay.Queries.GetObjects<GameObject>()) if (obj != null) pending.Enqueue(obj);
            while (pending.Count > 0)
            {
                if (++work % 64 == 0) yield return 0;
                GameObject obj = pending.Dequeue();
                if (obj == null || obj.HasBeenDestroyed || seen.ContainsKey(obj) || obj is Lot || obj is Terrain) continue;
                seen.Add(obj, true); capture.Entities.Add(obj);
                if (seen.Count > 32768) throw new InvalidOperationException("Containment catalog too large");
                Sims3.Gameplay.Inventory inventory = obj.Inventory;
                if (inventory != null && !inventories.ContainsKey(inventory))
                {
                    // Fridges on one home lot expose the same household storage.
                    // Inventory.Owner is the canonical hidden GameObject, not
                    // necessarily the visible object exposing this inventory.
                    GameObject owner = inventory.Owner as GameObject;
                    if (owner == null || owner.HasBeenDestroyed || !object.ReferenceEquals(owner.Inventory, inventory))
                        throw new InvalidOperationException("Inventory has no live canonical owner");
                    inventories.Add(inventory, true); pending.Enqueue(owner);
                    List<IGameObject> items = inventory.FindAll<IGameObject>(false);
                    if (items == null || items.Count > 2048) throw new InvalidOperationException("Inventory unreadable or too large");
                    StringBuilder row = new StringBuilder("I\t"); row.Append(NativeObjectId(owner)).Append('\t');
                    bool first = true;
                    foreach (IGameObject value in items)
                    {
                        GameObject item = value as GameObject;
                        if (item == null || item.HasBeenDestroyed) throw new InvalidOperationException("Inventory item has no live object description");
                        string id = NativeObjectId(item);
                        if (owners.ContainsKey(id)) throw new InvalidOperationException("Item appears in two inventories: " + id + " (" + item.GetType().FullName + "), owners " + owners[id] + " and " + NativeObjectId(obj) + " (" + obj.GetType().FullName + ")");
                        owners.Add(id, NativeObjectId(owner));
                        if (!first) row.Append(','); first = false;
                        row.Append(id); pending.Enqueue(item);
                    }
                    capture.Rows.Add(row.ToString());
                }
                if (!obj.InInventory)
                {
                    ObjectGuid parent = Slots.GetParentId(obj.ObjectId);
                    if (parent.IsValid)
                    {
                        GameObject parentObj = parent.ObjectFromId<GameObject>();
                        if (parentObj == null) throw new InvalidOperationException("Slot parent has no object description");
                        bool bone = false;
                        uint slot = (uint)Slots.GetParentSlot(obj.ObjectId, ref bone);
                        bool occupy = !bone && Slots.GetContainedObject(parent, slot).Value == obj.ObjectId.Value;
                        capture.Rows.Add("A\t" + NativeObjectId(obj) + "\t" + NativeObjectId(parentObj) + "\t" + slot.ToString(Inv) + "\t" + (bone ? "1" : "0") + (occupy ? "" : "\t0"));
                        pending.Enqueue(parentObj);
                    }
                    Slot[] names = Slots.GetContainmentSlotNames(obj.ObjectId);
                    if (names != null) foreach (Slot slot in names)
                    {
                        ObjectGuid[] children = Slots.GetChildren(obj.ObjectId, slot);
                        if (children == null) continue;
                        foreach (ObjectGuid child in children)
                        {
                            if (!child.IsValid) continue;
                            GameObject childObj = child.ObjectFromId<GameObject>();
                            if (childObj == null) throw new InvalidOperationException("Contained prop has no object description");
                            pending.Enqueue(childObj);
                        }
                    }
                }
            }
            foreach (GameObject obj in capture.Entities)
            {
                if (++work % 128 == 0) yield return 0;
                if (obj.InInventory && !owners.ContainsKey(NativeObjectId(obj))) throw new InvalidOperationException("Inventory flag without captured owner");
            }
        }

        private sealed class Placement
        {
            public string Child, Parent;
            public bool Inventory, Bone, Occupy;
            public uint Slot;
        }

        private static Dictionary<string, Placement> ParsePlacements(string[] lines)
        {
            Dictionary<string, Placement> placements = new Dictionary<string, Placement>();
            Dictionary<string, bool> inventoryOwners = new Dictionary<string, bool>();
            Dictionary<string, bool> slots = new Dictionary<string, bool>();
            foreach (string line in lines)
            {
                string[] f = line.Split('\t');
                if (f[0] == "I")
                {
                    if (f.Length != 3 || inventoryOwners.ContainsKey(f[1])) throw new InvalidOperationException("Invalid inventory frame");
                    inventoryOwners.Add(f[1], true);
                    if (f[2].Length == 0) continue;
                    foreach (string child in f[2].Split(','))
                    {
                        if (placements.ContainsKey(child) || child == f[1]) throw new InvalidOperationException("Duplicate inventory ownership");
                        Placement p = new Placement(); p.Child = child; p.Parent = f[1]; p.Inventory = true; placements.Add(child, p);
                    }
                }
                else if (f[0] == "A")
                {
                    if ((f.Length != 5 && f.Length != 6) || placements.ContainsKey(f[1]) || f[1] == f[2] || (f[4] != "0" && f[4] != "1") || (f.Length == 6 && f[5] != "0" && f[5] != "1")) throw new InvalidOperationException("Invalid slot attachment");
                    Placement p = new Placement(); p.Child = f[1]; p.Parent = f[2]; p.Slot = uint.Parse(f[3], Inv); p.Bone = f[4] == "1"; p.Occupy = !p.Bone && (f.Length == 5 || f[5] == "1");
                    string key = p.Parent + ":" + f[3];
                    if (p.Occupy && slots.ContainsKey(key)) throw new InvalidOperationException("Two items occupy the same slot");
                    if (p.Occupy) slots.Add(key, true);
                    placements.Add(p.Child, p);
                }
            }
            foreach (Placement p in placements.Values)
            {
                Dictionary<string, bool> path = new Dictionary<string, bool>();
                string id = p.Child;
                while (placements.ContainsKey(id))
                {
                    if (path.ContainsKey(id)) throw new InvalidOperationException("Containment cycle");
                    path.Add(id, true); id = placements[id].Parent;
                }
            }
            return placements;
        }

        private static void ApplyPlacements(Dictionary<string, Placement> desired)
        {
            // First take objects out of old owners. Never use normal TryToAdd: the
            // game may purge objects in an NPC inventory; temporary insertion avoids it.
            List<string> managedIds = new List<string>(MirrorManaged.Keys);
            foreach (Sim sim in LotManager.Actors)
                if (sim != null && sim.SimDescription != null) managedIds.Add(NativeObjectId(sim));
            foreach (string managed in managedIds)
            {
                GameObject item;
                try { item = NativeTarget(managed); }
                catch (InvalidOperationException) { continue; }
                if (item == null || item.HasBeenDestroyed) continue;
                Placement target; desired.TryGetValue(managed, out target);
                Sims3.Gameplay.Inventory inventory = item.ItemComp == null ? null : item.ItemComp.InventoryParent;
                GameObject owner = target != null && target.Inventory ? NativeTarget(target.Parent) : null;
                if (inventory != null && (owner == null || !object.ReferenceEquals(inventory, owner.Inventory)))
                    if (!inventory.TryToRemove(item, false)) throw new InvalidOperationException("Native inventory removal refused");
                ObjectGuid parent = Slots.GetParentId(item.ObjectId);
                if (parent.IsValid)
                {
                    bool bone = false; uint slot = (uint)Slots.GetParentSlot(item.ObjectId, ref bone);
                    bool occupy = !bone && Slots.GetContainedObject(parent, slot).Value == item.ObjectId.Value;
                    if (target == null || target.Inventory || parent.Value != NativeTarget(target.Parent).ObjectId.Value || slot != target.Slot || bone != target.Bone || occupy != target.Occupy)
                        Slots.DetachFromSlot(item.ObjectId);
                }
            }
            List<Placement> pending = new List<Placement>(desired.Values);
            Dictionary<string, bool> done = new Dictionary<string, bool>();
            while (pending.Count > 0)
            {
                bool progress = false;
                for (int i = pending.Count - 1; i >= 0; i--)
                {
                    Placement p = pending[i];
                    if (desired.ContainsKey(p.Parent) && !done.ContainsKey(p.Parent)) continue;
                    GameObject item = NativeTarget(p.Child), owner = NativeTarget(p.Parent);
                    if (p.Inventory)
                    {
                        if (owner.Inventory == null) throw new InvalidOperationException("Inventory owner has no native inventory");
                        if (item.ItemComp == null || !object.ReferenceEquals(item.ItemComp.InventoryParent, owner.Inventory))
                            if (!owner.Inventory.TryToAddTemporary(item)) throw new InvalidOperationException("Native inventory insertion refused");
                    }
                    else
                    {
                        bool bone = false; ObjectGuid parent = Slots.GetParentId(item.ObjectId);
                        uint slot = parent.IsValid ? (uint)Slots.GetParentSlot(item.ObjectId, ref bone) : 0;
                        bool occupy = parent.IsValid && !bone && Slots.GetContainedObject(parent, slot).Value == item.ObjectId.Value;
                        if (!parent.IsValid || parent.Value != owner.ObjectId.Value || slot != p.Slot || bone != p.Bone || occupy != p.Occupy)
                        {
                            // Preserve saved grip transforms when already attached. For
                            // a new grip the stream currently provides the bone only.
                            Vector3 offset = new Vector3(0, 0, 0), axis = new Vector3(0, 1, 0);
                            bool attached = p.Bone
                                ? Slots.IsSuccess(Slots.AttachToBone(item.ObjectId, owner.ObjectId, p.Slot, false, ref offset, ref axis, 0f))
                                : Slots.IsSuccess(Slots.AttachToSlot(item.ObjectId, owner.ObjectId, p.Slot, p.Occupy, false));
                            if (!attached) throw new InvalidOperationException("Native attachment refused: " + p.Child);
                        }
                    }
                    done[p.Child] = true; pending.RemoveAt(i); progress = true;
                }
                if (!progress) throw new InvalidOperationException("Unresolved containment dependency");
            }
        }
    }
}
