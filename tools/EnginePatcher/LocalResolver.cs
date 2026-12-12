using Mono.Cecil;

// Extracted S3SA filenames need not equal the embedded assembly names.
internal sealed class LocalResolver : DefaultAssemblyResolver
{
    internal LocalResolver(string directory)
    {
        AddSearchDirectory(directory);
        foreach (var path in Directory.GetFiles(directory, "*.dll"))
            RegisterAssembly(AssemblyDefinition.ReadAssembly(path, new ReaderParameters { AssemblyResolver = this }));
    }
}
