using System.Security.Cryptography;
using System.Text.Json;
using Mono.Cecil;
using Mono.Cecil.Cil;

// Operates on an explicitly supplied extracted DLL and writes a NEW copy.
// Never installs into Game/Bin or edits a game package in place.
internal static partial class Program
{
    private const string HookName = "Sims3Coop.Injected.AuthorityGate";
    private static string Hash(string path) => Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(path))).ToLowerInvariant();

    private static int Main(string[] args)
    {
        try
        {
            if (args.Length == 4 && args[0] == "inspect-il")
            {
                using var inspected = ModuleDefinition.ReadModule(args[1]);
                var type = inspected.GetType(args[2]) ?? throw new InvalidOperationException("Type missing");
                var methods = type.Methods.Where(m => m.Name == args[3] && m.HasBody).ToArray();
                if (methods.Length == 0) throw new InvalidOperationException("Method body missing");
                foreach (var method in methods)
                {
                    Console.WriteLine(method.FullName);
                    foreach (var instruction in method.Body.Instructions) Console.WriteLine(instruction.ToString());
                }
                return 0;
            }
            if (args.Length == 3 && args[0] == "inspect")
            {
                foreach (var path in Directory.GetFiles(args[1], "*.dll"))
                {
                    using var inspected = ModuleDefinition.ReadModule(path);
                    foreach (var type in Types(inspected.Types).Where(t => t.FullName.Contains(args[2])))
                        Console.WriteLine(JsonSerializer.Serialize(new { file = path, type = type.FullName, base_type = type.BaseType?.FullName, methods = type.Methods.Select(m => m.FullName).ToArray(),
                            fields = type.Fields.Select(f => f.FullName).ToArray(),
                            constants = type.Fields.Where(f => f.HasConstant).Select(f => new { name = f.Name, value = f.Constant }).ToArray(),
                            properties = type.Properties.Select(p => p.FullName).ToArray(),
                            method_details = type.Methods.Select(m => new { signature = m.FullName, access = m.IsPublic ? "public" : "nonpublic", parameters = m.Parameters.Select(p => new { name = p.Name, type = p.ParameterType.FullName }).ToArray() }).ToArray(),
                            constructors = type.Methods.Where(m => m.IsConstructor).Select(m => new { signature = m.FullName, parameters = m.Parameters.Select(p => p.Name).ToArray() }).ToArray() }));
                }
                return 0;
            }
            if (args.Length == 5 && args[0] == "proxy") { GenerateProxy(args[1], args[2], args[3], args[4]); return 0; }
            if (args.Length != 3 || args[0] != "patch") throw new ArgumentException("Usage: EnginePatcher patch <original.dll> <new.dll> | inspect <directory> <type-substring> | inspect-il <dll> <type> <method> | proxy <dll> <interface> <wrapper> <output.cs>");
            var input = Path.GetFullPath(args[1]);
            var output = Path.GetFullPath(args[2]);
            if (string.Equals(input, output, StringComparison.OrdinalIgnoreCase) || File.Exists(output))
                throw new InvalidOperationException("Output must be a new file, separate from the original");
            var sourceHash = Hash(input);
            var resolver = new LocalResolver(Path.GetDirectoryName(input)!);
            resolver.AddSearchDirectory(Path.GetDirectoryName(input)!);
            using var module = ModuleDefinition.ReadModule(input, new ReaderParameters { AssemblyResolver = resolver });
            if (module.Types.Any(t => t.FullName == HookName)) throw new InvalidOperationException("Assembly already contains this hook");
            var queue = Find(module, "Sims3.Gameplay.ActorSystems.InteractionQueue", "InsertInteraction",
                "System.Boolean", "Sims3.Gameplay.Interactions.InteractionInstance", "System.Int32");
            var replaceRoute = Find(module, "Sims3.Gameplay.Core.Terrain/GoHere", "ShouldReplace",
                "System.Boolean", "Sims3.Gameplay.Interactions.InteractionInstance");
            // Every mandatory signature must match before any output is written.
            var heartbeat = Find(module, "Sims3.Gameplay.Autonomy.Autonomy", "Update", "System.Void");
            var funds = Find(module, "Sims3.Gameplay.CAS.Household", "ModifyFamilyFunds", "System.Void", "System.Int32");
            var speedType = module.GetType("Sims3.Gameplay.Gameflow") ?? throw new InvalidOperationException("Missing Gameflow");
            var speeds = speedType.Methods.Where(m => m.Name == "SetGameSpeed" && m.IsStatic && m.HasBody && m.ReturnType.MetadataType == MetadataType.Void &&
                m.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(new[] { "Sims3.SimIFace.Gameflow/GameSpeed", "Sims3.Gameplay.Gameflow/SetGameSpeedContext" })).ToList();
            if (speeds.Count != 1) throw new InvalidOperationException("Unsupported speed control signature");
            var speed = speeds[0];
            var inventoryAdd = Find(module, "Sims3.Gameplay.Inventory", "TryToAdd", "System.Boolean", "Sims3.Gameplay.Interfaces.IGameObject");
            var inventoryTemporary = Find(module, "Sims3.Gameplay.Inventory", "TryToAddTemporary", "System.Boolean", "Sims3.Gameplay.Interfaces.IGameObject");
            var inventoryRemove = Find(module, "Sims3.Gameplay.Inventory", "TryToRemove", "System.Boolean", "Sims3.Gameplay.Interfaces.IGameObject", "System.Boolean");
            var hook = new TypeDefinition("Sims3Coop.Injected", "AuthorityGate",
                TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed | TypeAttributes.BeforeFieldInit, module.TypeSystem.Object);
            module.Types.Add(hook);
            var version = new FieldDefinition("Version", FieldAttributes.Public | FieldAttributes.Static | FieldAttributes.Literal | FieldAttributes.HasDefault, module.TypeSystem.Int32) { Constant = 4 };
            hook.Fields.Add(version);
            Inject(module, hook, queue, "Queue", queue.Parameters[0]);
            Inject(module, hook, replaceRoute, "ReplaceRoute", null);
            Inject(module, hook, heartbeat, "Heartbeat", null);
            Inject(module, hook, funds, "Funds", null);
            Inject(module, hook, speed, "Speed", speed.Parameters[0]);
            foreach (var method in new[] { inventoryAdd, inventoryTemporary, inventoryRemove })
                Inject(module, hook, method, "Inventory", null);
            var extended = PatchPresentationAndExecution(module, hook);
            var patched = new[] { queue, replaceRoute, heartbeat, funds, speed, inventoryAdd, inventoryTemporary, inventoryRemove }.Concat(extended).Distinct().ToArray();
            foreach (var method in patched) ExpandBranches(method);
            Directory.CreateDirectory(Path.GetDirectoryName(output)!);
            module.Write(output);
            // Re-read and verify that the persisted prefixes point at our local helper.
            using (var verified = ModuleDefinition.ReadModule(output))
            {
                foreach (var original in patched)
                {
                    var method = verified.GetType(original.DeclaringType.FullName).Methods.Single(m => m.FullName == original.FullName);
                    foreach (var instruction in method.Body.Instructions)
                    {
                        if (instruction.OpCode.OperandType == OperandType.ShortInlineBrTarget)
                            throw new InvalidOperationException("Unexpanded short branch in written method");
                        if (instruction.OpCode.OperandType == OperandType.InlineBrTarget &&
                            (instruction.Operand is not Instruction destination || !method.Body.Instructions.Contains(destination)))
                            throw new InvalidOperationException("Invalid written branch target");
                    }
                    if (!method.Body.Instructions.Any(i => i.Operand is MethodReference mr && mr.DeclaringType.FullName == HookName))
                        throw new InvalidOperationException("Written hook verification failed");
                }
            }
            if (Hash(input) != sourceHash) throw new InvalidOperationException("Original changed during patching");
            var report = new { format = 1, source_sha256 = sourceHash, output_sha256 = Hash(output),
                assembly = module.Assembly.Name.Name, branches = "expanded-verified", hooks = patched.Select(m => m.FullName).ToArray(),
                scope = "queue-heartbeat-funds-speed-inventory-hud-alarm-dispatch-execution; other direct native services require game validation" };
            File.WriteAllText(output + ".patch.json", JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = true }));
            Console.WriteLine(JsonSerializer.Serialize(report));
            return 0;
        }
        catch (Exception ex) { Console.Error.WriteLine(ex.Message); return 1; }
    }

    private static string Cs(TypeReference type)
    {
        if (type.MetadataType == MetadataType.Void) return "void";
        if (type is ByReferenceType br) return Cs(br.ElementType);
        if (type is ArrayType array) return Cs(array.ElementType) + "[]";
        if (type is GenericInstanceType) throw new InvalidOperationException("Generic proxy members are not supported");
        return "global::" + type.FullName.Replace('/', '+').Replace('+', '.');
    }
    private static string Quote(string value) => "\"" + value.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
    private static void GenerateProxy(string assembly, string interfaceName, string className, string output)
    {
        using var module = ModuleDefinition.ReadModule(assembly);
        var type = module.GetType(interfaceName) ?? throw new InvalidOperationException("Interface unavailable: " + interfaceName);
        if (!type.IsInterface || type.HasInterfaces || type.HasGenericParameters) throw new InvalidOperationException("Unsupported proxy interface shape");
        var source = new System.Text.StringBuilder("// Generated from the locally supplied interface. C# 2.0.\nnamespace Sims3Coop.Generated { public sealed class ");
        source.Append(className).Append(" : ").Append(Cs(type)).Append(" {\nprivate readonly ").Append(Cs(type)).Append(" inner;\npublic ").Append(className).Append('(').Append(Cs(type)).Append(" value) { inner=value; }\n");
        foreach (var ev in type.Events)
            source.Append("public event ").Append(Cs(ev.EventType)).Append(' ').Append(ev.Name).Append(" { add { inner.").Append(ev.Name).Append(" += value; } remove { inner.").Append(ev.Name).Append(" -= value; } }\n");
        foreach (var method in type.Methods.Where(m => !m.IsSpecialName))
        {
            if (method.HasGenericParameters || method.ReturnType is ByReferenceType) throw new InvalidOperationException("Unsupported proxy method");
            var parameters = method.Parameters.Select((p, i) => (p.ParameterType is ByReferenceType ? p.IsOut ? "out " : "ref " : "") + Cs(p.ParameterType) + " a" + i).ToArray();
            var arguments = method.Parameters.Select((p, i) => (p.ParameterType is ByReferenceType ? p.IsOut ? "out " : "ref " : "") + "a" + i).ToArray();
            var before = method.Parameters.Select((p, i) => p.IsOut ? "null" : "(object)a" + i).ToArray();
            var after = method.Parameters.Select((p, i) => "(object)a" + i).ToArray();
            var signature = method.Name + "(" + string.Join(",", method.Parameters.Select(p => p.ParameterType.FullName.Replace('/', '+'))) + ")";
            source.Append("public ").Append(Cs(method.ReturnType)).Append(' ').Append(method.Name).Append('(').Append(string.Join(",", parameters)).Append(") {\n");
            source.Append("global::Sims3Coop.Coop.BoundaryBefore(").Append(Quote(className)).Append(',').Append(Quote(signature)).Append(",new object[]{").Append(string.Join(",", before)).Append("});\n");
            if (method.ReturnType.MetadataType != MetadataType.Void) source.Append(Cs(method.ReturnType)).Append(" result = ");
            source.Append("inner.").Append(method.Name).Append('(').Append(string.Join(",", arguments)).Append(");\n");
            source.Append("global::Sims3Coop.Coop.BoundaryAfter(").Append(Quote(className)).Append(',').Append(Quote(signature)).Append(",new object[]{").Append(string.Join(",", after)).Append("},").Append(method.ReturnType.MetadataType == MetadataType.Void ? "null" : "(object)result").Append(");\n");
            if (method.ReturnType.MetadataType != MetadataType.Void) source.Append("return result;\n");
            source.Append("}\n");
        }
        if (type.HasProperties) throw new InvalidOperationException("Proxy properties require an explicit adapter");
        source.Append("} }\n");
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(output))!);
        File.WriteAllText(output, source.ToString());
    }

    private static MethodDefinition Find(ModuleDefinition module, string type, string name, string returns, params string[] parameters)
    {
        var target = module.GetType(type) ?? throw new InvalidOperationException("Unsupported engine: missing " + type);
        var methods = target.Methods.Where(m => m.Name == name && !m.IsStatic && m.HasBody &&
            m.ReturnType.FullName == returns && m.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(parameters)).ToList();
        if (methods.Count != 1) throw new InvalidOperationException("Unsupported engine signature: " + type + "." + name);
        var method = methods[0];
        if (method.Body.Instructions.Count == 0) throw new InvalidOperationException("Empty engine method");
        return method;
    }

    private static MethodDefinition Gate(ModuleDefinition module, TypeDefinition hook, string name)
    {
        var existing = hook.Methods.SingleOrDefault(m => m.Name == "Allow" + name);
        var gate = existing;
        if (gate is null)
        {
            var predicate = new GenericInstanceType(new TypeReference("System", "Predicate`1", module, module.TypeSystem.CoreLibrary));
            predicate.GenericArguments.Add(module.TypeSystem.Object);
            var callback = new FieldDefinition(name, FieldAttributes.Public | FieldAttributes.Static, predicate);
            hook.Fields.Add(callback);
            var invoke = new MethodReference("Invoke", module.TypeSystem.Boolean, predicate) { HasThis = true };
            // The !0 parameter must remain a generic type parameter of Predicate<T>.
            var predicateDefinition = new TypeReference("System", "Predicate`1", module, module.TypeSystem.CoreLibrary);
            var generic = new GenericParameter("T", predicateDefinition);
            predicateDefinition.GenericParameters.Add(generic);
            invoke.Parameters.Add(new ParameterDefinition(generic));
            gate = new MethodDefinition("Allow" + name, MethodAttributes.Public | MethodAttributes.Static, module.TypeSystem.Boolean);
            gate.Parameters.Add(new ParameterDefinition(module.TypeSystem.Object));
            hook.Methods.Add(gate);
            var il = gate.Body.GetILProcessor();
            var call = il.Create(OpCodes.Ldarg_0);
            il.Append(il.Create(OpCodes.Ldsfld, callback)); il.Append(il.Create(OpCodes.Dup));
            il.Append(il.Create(OpCodes.Brtrue, call)); il.Append(il.Create(OpCodes.Pop));
            il.Append(il.Create(OpCodes.Ldc_I4_1)); il.Append(il.Create(OpCodes.Ret));
            il.Append(call); il.Append(il.Create(OpCodes.Callvirt, invoke)); il.Append(il.Create(OpCodes.Ret));
        }
        return gate;
    }

    private static void Inject(ModuleDefinition module, TypeDefinition hook, MethodDefinition target, string name, ParameterDefinition? argument)
    {
        var gate = Gate(module, hook, name);
        var body = target.Body.GetILProcessor();
        var first = target.Body.Instructions[0];
        // No companion at world load. Bypass the helper and any boxing until
        // its callback exists. Fall through into the original try region.
        var resume = body.Create(OpCodes.Nop);
        body.InsertBefore(first, body.Create(OpCodes.Ldsfld, hook.Fields.Single(f => f.Name == name)));
        body.InsertBefore(first, body.Create(OpCodes.Brfalse, resume));
        body.InsertBefore(first, argument is null ? body.Create(OpCodes.Ldarg_0) : body.Create(OpCodes.Ldarg, argument));
        if (argument is not null && argument.ParameterType.IsValueType) body.InsertBefore(first, body.Create(OpCodes.Box, argument.ParameterType));
        body.InsertBefore(first, body.Create(OpCodes.Call, gate));
        body.InsertBefore(first, body.Create(OpCodes.Brtrue, resume));
        if (target.ReturnType.MetadataType == MetadataType.Boolean) body.InsertBefore(first, body.Create(OpCodes.Ldc_I4_0));
        body.InsertBefore(first, body.Create(OpCodes.Ret));
        body.InsertBefore(first, resume);
        target.Body.MaxStackSize = Math.Max(2, target.Body.MaxStackSize);
    }
}
