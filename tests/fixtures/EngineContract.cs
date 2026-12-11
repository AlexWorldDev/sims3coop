// TEST DOUBLE ONLY. These signatures let the real mod source run in a synthetic
// process. Passing this fixture is NOT evidence that the game API is compatible.
using System;
using System.Collections.Generic;
using System.Threading;

namespace Sims3.SimIFace
{
    [AttributeUsage(AttributeTargets.All)] public sealed class TunableAttribute : Attribute { }
    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float a, float b, float c) { x = a; y = b; z = c; }
    }
    public struct ObjectGuid { public ulong Value; }
    public struct ResourceKey { public override string ToString() { return "SYNTHETIC_RESOURCE"; } }
    public static class Gameflow { public enum GameSpeed { Pause, Normal, Double, Triple } }
    public class LoadSaveFileInfo : IDisposable { public string ID; public void Dispose() { } }
    public static class LoadSaveManager
    {
        public static LoadSaveFileInfo CreateLoadSaveFileInfo(string name) { return new LoadSaveFileInfo { ID = name }; }
        public static uint SaveGame(LoadSaveFileInfo info, bool travel) { return 0; }
    }
    public static class World { public static event EventHandler OnWorldLoadFinishedEventHandler; }
    public static class StopWatch { public enum TickStyles { Seconds } }
    public static class Simulator
    {
        public static Queue<Sims3.Gameplay.Utilities.OneShotFunctionTask> Tasks = new Queue<Sims3.Gameplay.Utilities.OneShotFunctionTask>();
        public static void AddObject(object task) { Tasks.Enqueue((Sims3.Gameplay.Utilities.OneShotFunctionTask)task); }
    }
}
namespace Sims3.Gameplay.Utilities
{
    public static class SimClock { public static long CurrentTicks = 1000; }
    public delegate void Function();
    public class OneShotFunctionTask
    {
        public Function Action;
        public OneShotFunctionTask(Function action, Sims3.SimIFace.StopWatch.TickStyles style, float delay) { Action = action; }
    }
}
namespace Sims3.Gameplay.CAS
{
    public class SimDescription
    {
        public static Dictionary<ulong, SimDescription> All = new Dictionary<ulong, SimDescription>();
        public ulong SimDescriptionId;
        public Sims3.Gameplay.Core.Household Household;
        public Sims3.Gameplay.Actors.Sim CreatedSim;
        public static SimDescription Find(ulong id) { return All.ContainsKey(id) ? All[id] : null; }
    }
}
namespace Sims3.Gameplay.Core
{
    public class Household
    {
        public static Household ActiveHousehold;
        public static List<Household> sHouseholdList = new List<Household>();
        public ulong HouseholdId;
        public int FamilyFunds;
        public string Name;
        public Lot LotHome;
        public void ModifyFamilyFunds(int delta) { FamilyFunds += delta; }
    }
    public class Lot : Sims3.Gameplay.Abstracts.GameObject { public ulong LotId; }
    public class Terrain : Sims3.Gameplay.Abstracts.GameObject
    {
        public static Terrain Singleton = new Terrain();
        public class GoHere : Sims3.Gameplay.Interactions.InteractionInstance
        {
            public static Sims3.Gameplay.Interactions.InteractionDefinition GetSingleton(Sims3.Gameplay.Actors.Sim sim, Sims3.SimIFace.Vector3 pos)
            { return new RouteDefinition(); }
            public void SetDestination(Sims3.SimIFace.Vector3 pos, bool flag) { }
        }
        public class RouteDefinition : Sims3.Gameplay.Interactions.InteractionDefinition
        {
            public override Sims3.Gameplay.Interactions.InteractionInstance CreateInstance(Sims3.Gameplay.Abstracts.GameObject target, Sims3.Gameplay.Actors.Sim actor, Sims3.Gameplay.Autonomy.InteractionPriority priority, bool a, bool b)
            { return new GoHere { Id = Next(), InteractionDefinition = this }; }
        }
    }
    public static class LotManager { public static List<Sims3.Gameplay.Actors.Sim> Actors = new List<Sims3.Gameplay.Actors.Sim>(); }
}
namespace Sims3.Gameplay.Actors
{
    public class AutonomyDouble
    {
        public int Disabled;
        public void IncrementAutonomyDisabled() { Disabled++; }
        public void DecrementAutonomyDisabled() { Disabled--; }
    }
    public class QueueDouble
    {
        public List<Sims3.Gameplay.Interactions.InteractionInstance> InteractionList = new List<Sims3.Gameplay.Interactions.InteractionInstance>();
        public void CancelAllInteractions() { InteractionList.Clear(); }
        public bool Add(Sims3.Gameplay.Interactions.InteractionInstance interaction) { InteractionList.Add(interaction); return true; }
        public void CancelInteraction(Sims3.Gameplay.Interactions.InteractionInstance interaction, bool flag) { InteractionList.Remove(interaction); }
    }
    public class MotivesDouble { public float GetValue(Sims3.Gameplay.ActorSystems.CommodityKind kind) { return 20; } }
    public class Sim : Sims3.Gameplay.Abstracts.GameObject
    {
        public Sims3.Gameplay.CAS.SimDescription SimDescription;
        public Sims3.Gameplay.Core.Household Household;
        public Sims3.Gameplay.Interactions.InteractionInstance CurrentInteraction;
        public MotivesDouble Motives = new MotivesDouble();
        public AutonomyDouble Autonomy = new AutonomyDouble();
        public QueueDouble InteractionQueue = new QueueDouble();
    }
}

namespace Sims3.Gameplay.Abstracts
{
    public class GameObject
    {
        public Sims3.SimIFace.ObjectGuid ObjectId;
        public Sims3.SimIFace.Vector3 Position;
        public Sims3.Gameplay.Core.Lot LotCurrent;
        public bool HasBeenDestroyed, Charred, InInventory;
        public void SetPosition(Sims3.SimIFace.Vector3 position) { Position = position; }
        public Sims3.SimIFace.ResourceKey GetResourceKey() { return new Sims3.SimIFace.ResourceKey(); }
        public List<Sims3.Gameplay.Interactions.InteractionObjectPair> GetAllInteractionsForActor(Sims3.Gameplay.Actors.Sim actor)
        { return new List<Sims3.Gameplay.Interactions.InteractionObjectPair>(); }
        public List<Sims3.Gameplay.Interactions.InteractionObjectPair> GetAllInventoryInteractionsForActor(Sims3.Gameplay.Actors.Sim actor)
        { return GetAllInteractionsForActor(actor); }
    }
}
namespace Sims3.Gameplay.Autonomy
{
    public enum InteractionPriorityLevel { UserDirected }
    public class InteractionPriority { public InteractionPriority(InteractionPriorityLevel level) { } }
}
namespace Sims3.Gameplay.ActorSystems { public enum CommodityKind { Hunger, Energy, Bladder, Social, Hygiene, Fun } }
namespace Sims3.Gameplay.Interactions
{
    public class InteractionInstance { public ulong Id; public InteractionDefinition InteractionDefinition; }
    public class InteractionObjectPair { public InteractionDefinition InteractionDefinition; }
    public class InteractionDefinition
    {
        private static ulong sNext;
        protected static ulong Next() { return ++sNext; }
        public virtual InteractionInstance CreateInstance(Sims3.Gameplay.Abstracts.GameObject target, Sims3.Gameplay.Actors.Sim actor, Sims3.Gameplay.Autonomy.InteractionPriority priority, bool a, bool b)
        { return new InteractionInstance { Id = Next(), InteractionDefinition = this }; }
    }
}
namespace Sims3.Gameplay
{
    public static class Gameflow
    {
        public enum SetGameSpeedContext { GameStates }
        public static Sims3.SimIFace.Gameflow.GameSpeed CurrentGameSpeed;
        public static void SetGameSpeed(Sims3.SimIFace.Gameflow.GameSpeed speed, SetGameSpeedContext context) { CurrentGameSpeed = speed; }
    }
    public static class GameStates { public static bool HasTravelData; public static string MovingWorldName; }
    public static class Queries { public static T[] GetObjects<T>() { return new T[0]; } }
}
namespace Sims3.UI
{
    public class OptionsDouble { public bool CanSaveGame() { return true; } }
    public class Responder
    {
        public static Responder Instance = new Responder();
        public OptionsDouble OptionsModel = new OptionsDouble();
    }
}

internal static class SyntheticGame
{
    private static void Main(string[] args)
    {
        bool second = args.Length > 0 && args[0] == "two";
        var own = new Sims3.Gameplay.Core.Household { HouseholdId = second ? 202UL : 101UL, FamilyFunds = second ? 17000 : 16000, Name = "FixtureOwn" };
        var remote = new Sims3.Gameplay.Core.Household { HouseholdId = second ? 101UL : 202UL, FamilyFunds = second ? 16000 : 17000, Name = "FixtureRemote" };
        Sims3.Gameplay.Core.Household.ActiveHousehold = own;
        Sims3.Gameplay.Core.Household.sHouseholdList.Add(own);
        Sims3.Gameplay.Core.Household.sHouseholdList.Add(remote);
        var one = MakeSim(second ? 2001UL : 1001UL, own, second ? 999UL : 11UL);
        var two = MakeSim(second ? 1001UL : 2001UL, remote, second ? 11UL : 999UL);
        if (second) one.SetPosition(new Sims3.SimIFace.Vector3(2500, 0, 500));
        Sims3Coop.Coop.OnWorldLoaded(null, EventArgs.Empty);
        for (int tick = 0; tick < 240; tick++)
        {
            Thread.Sleep(250);
            if (Sims3.SimIFace.Simulator.Tasks.Count > 0) Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
            Console.WriteLine("REPORT|" + two.Position.x.ToString(System.Globalization.CultureInfo.InvariantCulture) + "|" +
                remote.FamilyFunds + "|" + two.Autonomy.Disabled);
        }
        GC.KeepAlive(one);
    }

    private static Sims3.Gameplay.Actors.Sim MakeSim(ulong id, Sims3.Gameplay.Core.Household household, ulong lot)
    {
        var desc = new Sims3.Gameplay.CAS.SimDescription { SimDescriptionId = id, Household = household };
        var sim = new Sims3.Gameplay.Actors.Sim { SimDescription = desc, Household = household,
            LotCurrent = new Sims3.Gameplay.Core.Lot { LotId = lot }, Position = new Sims3.SimIFace.Vector3(10, 0, 20) };
        desc.CreatedSim = sim;
        Sims3.Gameplay.CAS.SimDescription.All.Add(id, desc);
        Sims3.Gameplay.Core.LotManager.Actors.Add(sim);
        return sim;
    }
}
